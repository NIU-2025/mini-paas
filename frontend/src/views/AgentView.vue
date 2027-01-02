<script setup>
import AnswerFeedback from '../components/AnswerFeedback.vue'
import { useRoute as useDiagnosisRoute } from 'vue-router'
const diagnosisTarget=useDiagnosisRoute().query.diagnose
function takeTarget(){
  const legacy=typeof diagnosisTarget==='string' && /^(event|incident|alert|run)_id=([a-f0-9-]{36})$/.exec(diagnosisTarget)
  const target=window.history.state?.diagnosis || (legacy && {kind:legacy[1],id:legacy[2]})
  if(!target || !['event','incident','alert','run'].includes(target.kind)||!/^[a-zA-Z0-9_-]{1,64}$/.test(target.id))return
  const url=new URL(location.href)
  url.searchParams.delete('diagnose')
  window.history.replaceState({...window.history.state,diagnosis:null,current:url.pathname+url.search},'',url)
  return {kind:target.kind,id:target.id}
}
import { computed, nextTick, onMounted, onUnmounted, ref, watch } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { marked } from 'marked'
import DOMPurify from 'dompurify'
import { useUserStore } from '../stores/user'
import { actionLabel, statusLabel, statusRetryDelay } from '../utils/platformOperation'
import PlatformOperation from '../components/PlatformOperation.vue'
import ImageBuildPreview from '../components/image-build/ImageBuildPreview.vue'
import BuildProgress from '../components/image-build/BuildProgress.vue'
import ConversationList from '../components/ConversationList.vue'
import { useMobileViewport } from '../composables/useMobileViewport'
import * as agent from '../api/agent'
import api from '../api/client'
import { formatMessageTime } from '../utils/messageTime'
import { activeRun, completedCount, itemLabels, pendingCards } from '../utils/operationPlan'
import KnowledgeDetail from '../components/KnowledgeDetail.vue'
import { locator } from '../utils/knowledge'
const source = ref(null)

const conversations = ref([]), current = ref(null), messages = ref([]), input = ref('')
const hasOlder = ref(false)
const busy = ref(false), runId = ref(null), stage = ref(''), memories = ref([]), memoryOpen = ref(false)
const memoryLoading = ref(false), memoryError = ref(false), operationsLoading = ref(false), operationsError = ref(false)
const pendingRequest = ref(null)
const operationOpen = ref(false), operations = ref([]), operationPage = ref(1)
const operationAction = ref(''), operationStatus = ref(''), approvals = ref([]), plan = ref(null), deciding = ref(''), now = ref(Date.now())
const compact = useMobileViewport(1024)
const historyOpen = ref(false)
const creating = ref(false), loading = ref(false), loadingOlder = ref(false)
const locked = computed(() => busy.value || creating.value || !!deciding.value)
const models = ref(null)
const modelNotice = computed(() => {
  if (!models.value) return ''
  if (!models.value.llm) return '配置读取失败，请刷新重试。'
  if (!models.value.llm.configured) return '请在模型服务中配置并启用个人大语言模型。'
  if (!models.value.reranker?.configured) return '知识库问答还需配置个人重排序模型，普通对话可用。'
  return ''
})
const composerDisabled = computed(() => locked.value || loading.value || !!runId.value || !models.value?.llm?.configured)
onMounted(async () => {
  try { models.value = (await api.get('/model-services/personal')).data }
  catch { models.value = {} }
})
const messageList = ref(null), messageStack = ref(null)
const lifetime = new AbortController()
let timer, observer, statusController, selection = 0
let runFailures = 0
let followLatest = true

watch(compact, () => { historyOpen.value = false })

function trackScroll() {
  const list = messageList.value
  followLatest = list.scrollHeight - list.scrollTop - list.clientHeight < 48
}

function scrollToLatest() {
  const list = messageList.value
  if (list && followLatest) list.scrollTop = list.scrollHeight
}

function handleComposerKeydown(event) {
  if (event.key !== 'Enter' || event.shiftKey || event.isComposing || event.keyCode === 229) return
  event.preventDefault()
  if (event.repeat || composerDisabled.value || !input.value.trim()) return
  send(false)
}

const runLabels = { queued: '排队中', running: '执行中', preparing_approval: '准备确认', awaiting_approval: '等待确认', resume_pending: '等待恢复', waiting_external: '等待外部确认', partial: '部分完成', succeeded: '已完成', failed: '失败', cancelled: '已取消', interrupted: '已中断' }
const buildTaskId = ref(null)
const platformResult = ref(null), platformOffline = ref(false)
const operationKey = 'mini-paas-platform-operation-' + useUserStore().user?.id
const trackedId = ref(sessionStorage.getItem(operationKey))
let operationTimer, checkingOperation = false, failedChecks = 0, nextCheck = 0

function trackOperation(op) {
  if (!op?.platform_preview) return
  trackedId.value = op.operation_id
  sessionStorage.setItem(operationKey, op.operation_id)
  platformResult.value = op
  platformOffline.value = false
  failedChecks = nextCheck = 0
}

async function refreshOperation() {
  const id = trackedId.value
  if (!id || checkingOperation || lifetime.signal.aborted) return
  checkingOperation = true
  try {
    const result = await agent.getOperation(id)
    if (id === trackedId.value && !lifetime.signal.aborted) trackOperation(result)
  } catch {
    if (id === trackedId.value) {
      platformOffline.value = true
      failedChecks++
      const delay = statusRetryDelay(failedChecks, 4000)
      nextCheck = delay === null ? Infinity : Date.now() + delay
    }
  } finally { checkingOperation = false }
}

function dismissOperation() {
  sessionStorage.removeItem(operationKey)
  trackedId.value = null
  platformResult.value = null
  platformOffline.value = false
  failedChecks = nextCheck = 0
}

const previewLabel = { instance_id: '实例 ID', name: '名称', image_id: '镜像 ID', image_ref: '镜像', cpu_millicores: 'CPU (m)', memory_mib: '内存 (MiB)', storage_gib: '磁盘 (GiB)', ssh_enabled: '启用 SSH' }
const expiryTime = value => value ? Date.parse(/[zZ]|[+-]\d\d:\d\d$/.test(value) ? value : value + 'Z') : 0
const remaining = value => Math.max(0, Math.ceil((expiryTime(value) - now.value) / 1000))
async function loadOperations() {
  operationOpen.value = true; operationsLoading.value = true
  try { operations.value = (await agent.operationAudits({ page: operationPage.value, page_size: 20, action: operationAction.value || undefined, status: operationStatus.value || undefined })).items; operationsError.value = false }
  catch { operationsError.value = true; ElMessage.error('无法加载操作记录') }
  finally { operationsLoading.value = false }
}
const messageKey = (message, index) => message.sequence_no ?? 'pending-' + index
const html = text => DOMPurify.sanitize(marked.parse(text || '', { breaks: true }), { FORBID_TAGS: ['a','img','iframe','form','svg','video','audio','style'] })
async function refresh() { conversations.value = await agent.listConversations() }
function resetConversation(item) {
  runFailures = 0
  buildTaskId.value = null
  selection++
  cancelStatusCheck()
  historyOpen.value = false
  loadingOlder.value = false
  loading.value = false
  pendingRequest.value = null
  approvals.value = []
  plan.value = null
  runId.value = item?.active_run_id || null
  stage.value = ''
  current.value = item
  if (item) sessionStorage.setItem('mini-paas-agent-conversation', item.id)
  else sessionStorage.removeItem('mini-paas-agent-conversation')
  messages.value = []
  hasOlder.value = false
  followLatest = true
}

async function select(item) {
  if (locked.value) return
  resetConversation(item)
  const request = selection
  loading.value = true
  try {
    const loaded = await agent.listMessages(item.id)
    if (request !== selection) return
    messages.value = loaded
    hasOlder.value = loaded.length === 100
    await nextTick()
    scrollToLatest()
    if (runId.value) await checkRun()
  } catch {
    if (request === selection) ElMessage.error('无法加载对话，请重试')
  } finally {
    if (request === selection) loading.value = false
  }
}

async function loadOlder() {
  const before = messages.value[0]?.sequence_no
  if (!before || !current.value || loadingOlder.value) return
  const request = selection
  loadingOlder.value = true
  try {
    const older = await agent.listMessages(current.value.id, before)
    if (request !== selection || messages.value[0]?.sequence_no !== before) return
    // Anchor the first visible batch even when the load button disappears.
    const list = messageList.value
    const first = messageStack.value.firstElementChild
    const top = first.getBoundingClientRect().top
    followLatest = false
    messages.value = [...older, ...messages.value]
    hasOlder.value = older.length === 100
    await nextTick()
    if (request !== selection) return
    list.scrollTop += messageStack.value.children[older.length].getBoundingClientRect().top - top
    trackScroll()
  } catch {
    if (request === selection) ElMessage.error('无法加载更早消息')
  } finally {
    if (request === selection) loadingOlder.value = false
  }
}

async function create() {
  if (locked.value) return
  creating.value = true
  try {
    const item = await agent.createConversation('新对话')
    if (lifetime.signal.aborted) return
    resetConversation(item)
    try { await refresh() } catch { ElMessage.warning('对话已创建，但会话列表刷新失败') }
  } catch { ElMessage.error('无法创建对话，请重试')
  } finally {
    creating.value = false
  }
}
async function rename(item) {
  try {
    const { value } = await ElMessageBox.prompt('输入新标题', '修改标题', { inputValue: item.title, inputValidator: v => !!v?.trim() })
    await agent.updateConversation(item.id, { title: value.trim() })
    if (current.value?.id === item.id) current.value.title = value.trim()
    try { await refresh() } catch { ElMessage.warning('标题已修改，但会话列表刷新失败') }
  } catch (error) { if (error !== 'cancel' && error !== 'close') ElMessage.error('修改标题失败，请重试') }
}
async function remove(item) {
  try {
    await ElMessageBox.confirm('删除后聊天记录将被清除。', '删除对话', { type: 'warning' })
    await agent.deleteConversation(item.id)
    if (current.value?.id === item.id) resetConversation(null)
    try { await refresh() } catch { ElMessage.warning('对话已删除，但会话列表刷新失败') }
  } catch (error) { if (error !== 'cancel' && error !== 'close') ElMessage.error('删除对话失败，请重试') }
}
function requestId() {
  if (crypto.randomUUID) return crypto.randomUUID()
  const bytes = crypto.getRandomValues(new Uint8Array(16)); bytes[6] = (bytes[6] & 15) | 64; bytes[8] = (bytes[8] & 63) | 128
  const h = Array.from(bytes, x => x.toString(16).padStart(2, '0')).join('')
  return `${h.slice(0, 8)}-${h.slice(8, 12)}-${h.slice(12, 16)}-${h.slice(16, 20)}-${h.slice(20)}`
}
async function send(retry = false, target = null) {
  const text = retry ? pendingRequest.value?.message : input.value.trim()
  if (!text || composerDisabled.value) return
  try {
    if (!current.value) await create()
    if (lifetime.signal.aborted || composerDisabled.value || !current.value) return
    followLatest = true
    const id = current.value.id
    if (!retry) messages.value.push({ role: 'user', content: text }, { role: 'assistant', content: '' })
    nextTick(scrollToLatest)
    const answer = messages.value[messages.value.length - 1]
    if (retry) answer.content = ''
    plan.value = null; approvals.value = []
    input.value = ''; busy.value = true; runId.value = null; stage.value = '正在连接'
    if (!retry) pendingRequest.value = { request_id: requestId(), message: text, ...(target?{diagnose_target:target}:{}) }
    let terminalEvent = false, existingRun = false
    await agent.chat(id, pendingRequest.value, ({ event, data }) => {
      if (event === 'run_started') runId.value = data.run_id
      if (event === 'status') stage.value = data.message
      if (event === 'tool_started') stage.value = data.message || '正在查询资源'
      if (event === 'tool_completed') stage.value = '正在整理查询结果'
      if (event === 'tool_failed') stage.value = '部分查询未完成，正在整理结果'
      if (event === 'message_delta') answer.content += data.content
      if (['run_completed','error','run_cancelled'].includes(event)) {
        answer.result_summary = data.result_summary || { status: data.status || (event === 'error' ? 'failed' : 'cancelled') }
      }
      if (event === 'run_cancelled') { answer.created_at = data.created_at; answer.sources = data.sources; terminalEvent = true; stage.value = '已取消'; runId.value = null; pendingRequest.value = null }
      if (event === 'run_completed') { answer.sources = data.sources; answer.created_at = data.created_at; terminalEvent = true; stage.value = runLabels[data.status] || '已完成'; runId.value = null; pendingRequest.value = null }
      if (event === 'error') { answer.created_at = data.created_at; answer.sources = data.sources; terminalEvent = true; stage.value = data.message; runId.value = null; pendingRequest.value = null; ElMessage.error(data.message) }
      if (event === 'approval_required') { terminalEvent = true; approvals.value = [data]; runId.value = data.run_id; pendingRequest.value = null; stage.value = '等待确认' }
      if (event === 'operation_plan_required') {
        terminalEvent = true
        plan.value = data
        runId.value = data.run_id
        approvals.value = pendingCards({ status: data.status, operation_plan: data })
        stage.value = runLabels[data.status] || '正在更新操作计划'
        pendingRequest.value = null
        existingRun = true
      }
      if (event === 'existing_run') { existingRun = true; runId.value = data.run_id; stage.value = `任务状态：${data.status}` }
    }, lifetime.signal)
    if (lifetime.signal.aborted) return
    if (answer.result_summary?.status==='succeeded' && current.value?.id===id) {
      const list=await agent.listMessages(id).catch(()=>[])
      const last=list.at(-1)
      if(last?.can_feedback && last.content===answer.content && last.created_at===answer.created_at) Object.assign(answer,last)
    }
    if (existingRun) await checkRun()
    else if (!terminalEvent) stage.value = '连接中断，结果待核验，请查询任务状态。'
    await refresh()
    setTimeout(() => { if (!lifetime.signal.aborted && current.value?.id === id) refresh().catch(() => {}) }, 11000)
  } catch (error) {
    if (lifetime.signal.aborted) return
    stage.value = '连接中断，任务可能仍在执行，请刷新对话或查询状态'
    ElMessage.warning(stage.value)
  }
  finally { busy.value = false; scheduleCheck() }
}
async function stop() {
  if (!runId.value) return
  const id = runId.value
  try {
    await agent.cancelRun(id)
    if (runId.value !== id) return
    stage.value = plan.value ? '已请求取消，已提交操作仍将继续协调' : '已请求停止，正在等待当前操作结束'
    if (!busy.value) { cancelStatusCheck(); await checkRun() }
  } catch { ElMessage.error('停止请求未成功，请查询任务状态后重试') }
}

function cancelStatusCheck() {
  clearTimeout(timer)
  statusController?.abort()
  statusController = null
}

async function checkRun() {
  if (!runId.value || !current.value || statusController || lifetime.signal.aborted) return
  const controller = new AbortController()
  statusController = controller
  const id = runId.value, conversationId = current.value.id
  try {
    const run = await agent.getRun(id, controller.signal)
    if (controller.signal.aborted || runId.value !== id) return
    stage.value = `任务状态：${runLabels[run.status] || run.status}`
    plan.value = run.operation_plan || null
    approvals.value = pendingCards(run)
    if (run.operation?.approval_status === 'approved') trackOperation(run.operation)
    if (!activeRun(run.status)) {
      const loaded = await agent.listMessages(conversationId, undefined, controller.signal)
      if (controller.signal.aborted || runId.value !== id) return
      if (run.operation?.action_type === 'image_build' && run.operation.approval_status === 'approved') {
        buildTaskId.value = run.operation.resource_id
      }
      runId.value = null
      plan.value = null
      pendingRequest.value = null
      // Keep any pages the user opened while this task was running.
      const previous = loaded.length === 100
        ? messages.value.filter(message => message.sequence_no < loaded[0].sequence_no)
        : []
      messages.value = [...previous, ...loaded]
      if (!previous.length) hasOlder.value = loaded.length === 100
      await refresh()
    }
    runFailures = 0
  } catch (error) {
    if (!controller.signal.aborted) {
      runFailures++
      stage.value = statusRetryDelay(runFailures) === null
        ? '已暂停自动查询，连接恢复后请手动查询状态，勿重复提交。'
        : '连接中断，结果待核验，正在等待重连。'
      if (platformResult.value?.run_id === id && !platformResult.value.finished_at) platformOffline.value = true
    }
  } finally {
    if (statusController === controller) { statusController = null; scheduleCheck() }
  }
}
async function decide(approval, decision) {
  if (!approval || deciding.value || remaining(approval.expires_at) <= 0) return
  deciding.value = approval.operation_id
  cancelStatusCheck()
  trackOperation(approval)
  const operationId = approval.operation_id, conversationId = current.value?.id
  try {
    await agent.decideOperation(operationId, decision)
    if (current.value?.id !== conversationId) return
    approvals.value = approvals.value.filter(card => card.operation_id !== operationId)
    stage.value = '决定已提交，正在更新状态'
    await checkRun()
  } catch (error) {
    if (approval.platform_preview) {
      platformOffline.value = true
      approvals.value = approvals.value.filter(card => card.operation_id !== operationId)
      await refreshOperation()
    }
    ElMessage.warning(error.response?.data?.detail || '决定状态待核验，请查询操作记录，勿重复提交。')
    if (current.value?.id === conversationId) await checkRun().catch(() => {})
  }
  finally { deciding.value = ''; scheduleCheck() }
}
async function openMemories() { memoryOpen.value = true; memoryLoading.value = true; try { memories.value = await agent.listMemories(); memoryError.value = false } catch { memoryError.value = true; ElMessage.error('无法加载记忆') } finally { memoryLoading.value = false } }
async function editMemory(item) {
  try {
    const { value } = await ElMessageBox.prompt('输入记忆内容（JSON）', '修改记忆', { inputValue: JSON.stringify(item.memory_value) })
    let parsed
    try { parsed = JSON.parse(value) } catch { ElMessage.error('JSON 格式无效'); return }
    await agent.updateMemory(item.id, parsed); await openMemories()
  } catch (error) { if (error !== 'cancel' && error !== 'close') ElMessage.error('修改记忆失败') }
}
async function removeMemory(item) {
  try { await ElMessageBox.confirm('删除后该记忆不会再次用于对话。', '删除记忆', { type: 'warning' }); await agent.deleteMemory(item.id); await openMemories() }
  catch (error) { if (error !== 'cancel' && error !== 'close') ElMessage.error('删除记忆失败') }
}
function scheduleCheck() {
  clearTimeout(timer)
  const delay = statusRetryDelay(runFailures)
  if (delay !== null && runId.value && !lifetime.signal.aborted) {
    timer = setTimeout(() => {
      if (locked.value || loading.value) scheduleCheck()
      else checkRun().catch(() => {})
    }, delay)
  }
}

let countdown
onMounted(() => {
  const target=useUserStore().hasRole('admin') && takeTarget()
  observer = new ResizeObserver(scrollToLatest)
  observer.observe(messageStack.value)
  observer.observe(messageList.value)
  const initial = selection
  refresh().then(() => {
    if (selection !== initial || lifetime.signal.aborted) return
    if(target)return create().then(async()=>{
      if(!current.value||lifetime.signal.aborted)return
      const label={event:'这条日志',alert:'这次告警',incident:'这组异常',run:'这次助手运行'}[target.kind]
      input.value='请分析'+label+'的原因和影响，判断是否需要处理，并给出优先建议。'
      await nextTick()
      return send(false,target)
    })
    const lastId = sessionStorage.getItem('mini-paas-agent-conversation')
    const item = conversations.value.find(c => c.id === lastId) || conversations.value.find(c => c.active_run_id)
    if (item) select(item)
  }).catch(() => ElMessage.error('无法加载对话'))
  refreshOperation()
  operationTimer = setInterval(() => {
    if (trackedId.value && !platformResult.value?.finished_at && Date.now() >= nextCheck) refreshOperation()
  }, 4000)
  countdown = setInterval(() => { if (approvals.value.length) now.value = Date.now() }, 1000)
})
onUnmounted(() => {
  selection++
  clearInterval(operationTimer)
  clearInterval(countdown)
  observer.disconnect()
  cancelStatusCheck()
  lifetime.abort()
})
</script>
<template>
  <main class="agent-page">
    <div class="agent-layout">
      <el-drawer v-if="compact" v-model="historyOpen" title="会话列表" direction="ltr" size="min(320px, 90vw)" append-to-body>
        <ConversationList :conversations="conversations" :selected-id="current?.id" :disabled="locked"
                          @create="create" @select="select" @rename="rename" @remove="remove">
          <template #tools>
            <el-button size="small" @click="$router.push('/model-services')">模型服务</el-button>
            <el-button size="small" @click="historyOpen = false; operationPage = 1; loadOperations()">操作记录</el-button>
            <el-button size="small" @click="historyOpen = false; openMemories()">管理记忆</el-button>
          </template>
        </ConversationList>
      </el-drawer>
      <aside v-else class="surface-panel history" aria-label="会话列表">
        <ConversationList :conversations="conversations" :selected-id="current?.id" :disabled="locked"
                          @create="create" @select="select" @rename="rename" @remove="remove">
          <template #tools>
            <el-button size="small" @click="$router.push('/model-services')">模型服务</el-button>
            <el-button size="small" @click="operationPage = 1; loadOperations()">操作记录</el-button>
            <el-button size="small" @click="openMemories">管理记忆</el-button>
          </template>
        </ConversationList>
      </aside>

      <section class="surface-panel chat" aria-label="助手对话">
        <header class="chat-heading">
          <div class="chat-title-row">
            <el-button v-if="compact" size="small" class="history-toggle" @click="historyOpen = true">会话列表</el-button>
            <strong>{{ current?.title || '新对话' }}</strong>
          </div>
          <span v-if="busy" role="status">{{ stage || '正在处理' }}</span>
        </header>
        <div v-if="modelNotice" class="model-notice" role="status">{{ modelNotice }}</div>
        <div ref="messageList" class="message-list" aria-live="polite" @scroll="trackScroll">
          <el-button v-if="hasOlder" class="load-older" text :loading="loadingOlder" @click="loadOlder">加载更早消息</el-button>
          <div v-if="!messages.length" class="empty">
            <span v-if="loading">正在加载对话…</span>
            <template v-else>
              <strong>有什么可以帮你？</strong>
              <span>询问实例、资源配额或集群状态。</span>
            </template>
          </div>
          <div ref="messageStack" class="message-stack">
            <article v-for="(message, index) in messages" :key="messageKey(message, index)"
                     v-memo="[message.role, message.content, message.sources, message.created_at, message.result_summary, message.message_status, message.can_feedback]" class="message" :class="message.role">
              <strong>{{ message.role === 'user' ? '我' : 'AI 助手' }}</strong>
              <div class="message-content" v-html="html(message.content)"></div>
              <div v-if="message.role === 'assistant' && message.result_summary" class="result-summary" role="status">
                <strong>{{ runLabels[message.result_summary.status] || '状态未知' }}</strong>
                <span v-if="message.result_summary.degraded"> · 已降级</span>
                <div v-for="notice in message.result_summary.notices" :key="notice">{{ notice }}</div>
              </div>
              <div v-else-if="message.role === 'assistant' && message.message_status === 'partial'" class="result-summary">本条回复不完整</div>
              <AnswerFeedback v-if="message.can_feedback" :key="message.id" :message="message" :question="messages[index-1]?.role==='user'?messages[index-1].content:''" />
              <div v-if="message.sources?.length" class="sources">
                <el-button v-for="s in message.sources" :key="s.source_id" text type="primary" @click="source = s">
                  [{{ s.source_id }}] {{ s.title }} · V{{ s.version_number }} · {{ locator(s.source_locator) }}
                </el-button>
              </div>
              <time v-if="message.role === 'assistant' && formatMessageTime(message.created_at)" class="message-time">{{ formatMessageTime(message.created_at) }}</time>
            </article>
          </div>
        </div>

        <section v-if="trackedId" class="approval-card">
          <div class="approval-details">
            <strong>平台操作 · {{ trackedId }}</strong>
            <p v-if="platformOffline">连接中断或暂时无法核验，请保留编号，恢复后查看操作记录，勿重复提交。</p>
            <template v-if="platformResult">
              <p>{{ actionLabel[platformResult.action_type] }} · {{ statusLabel(platformResult.approval_status) }} · {{ statusLabel(platformResult.execution_status) }}</p>
              <PlatformOperation :operation="platformResult" />
            </template>
            <el-button link type="primary" @click="refreshOperation">刷新状态</el-button>
            <el-button link @click="dismissOperation">收起</el-button>
          </div>
        </section>
        <section v-if="plan || approvals.length" class="plan-panel" aria-label="操作计划与审批">
          <div v-if="plan" class="plan-summary" aria-live="polite">
            <strong>操作计划 · {{ completedCount(plan) }}/{{ plan.total_items }} 项已结束</strong>
            <div v-for="item in plan.items" :key="item.id" class="plan-row">
              <span>{{ item.sequence_no + 1 }}. {{ actionLabel[item.action_type] }} {{ item.resource_name }}</span>
              <span>{{ itemLabels[item.status] || item.status }}</span>
              <small v-if="item.depends_on.length && item.status === 'planned'">等待第 {{ plan.items.filter(i => item.depends_on.includes(i.id)).map(i => i.sequence_no + 1).join('、') }} 项成功</small>
              <small v-if="item.result_summary">{{ item.result_summary }}</small>
            </div>
            <p v-if="approvals.length > 1">请逐项确认或拒绝。本批全部决定后执行已确认的操作。</p>
          </div>
          <div v-for="approval in approvals" :key="approval.operation_id" class="approval-card" role="region" aria-label="操作确认">
          <div class="approval-details">
            <strong>请确认操作：{{ actionLabel[approval.action_type] || approval.action_type }}</strong>
            <template v-if="approval.platform_preview">
              <PlatformOperation :operation="approval" />
              <router-link :to="{ path: '/admin/tools', query: { tab: 'operations', operation_id: approval.operation_id } }" target="_blank">查看业务操作审计</router-link>
            </template>
            <ImageBuildPreview v-else-if="approval.preview?.build" :plan="approval.preview.build" />
            <p v-else>实例：{{ approval.resource_name }}　工作空间：{{ approval.namespace }}</p>
            <dl v-if="approval.preview"><template v-for="(value, key) in approval.preview" :key="key"><template v-if="previewLabel[key]"><dt>{{ previewLabel[key] }}</dt><dd>{{ typeof value === 'boolean' ? (value ? '是' : '否') : value }}</dd></template></template></dl>
            <p v-if="approval.preview?.image">镜像：{{ approval.preview.image.display_name || approval.preview.image.image_id }}（{{ approval.preview.image.image_ref }}）；支持 SSH：{{ approval.preview.image.ssh_supported ? '是' : '否' }}</p>
            <p v-if="approval.action_type === 'delete'">删除将清理该实例的工作空间、PVC 和持久化数据，无法通过取消计划恢复。</p>
            <p v-if="approval.action_type === 'stop'">将停止该实例的工作负载，保留工作空间。</p>
          </div>
          <div class="approval-actions">
            <span v-if="remaining(approval.expires_at) > 0">剩余 {{ remaining(approval.expires_at) }} 秒</span>
            <span v-else>申请已到期，等待更新</span>
            <el-button type="primary" :loading="deciding === approval.operation_id" :disabled="!!deciding || remaining(approval.expires_at) <= 0" @click="decide(approval, 'approved')">确认</el-button>
            <el-button :disabled="!!deciding || remaining(approval.expires_at) <= 0" @click="decide(approval, 'rejected')">拒绝</el-button>
          </div>
          </div>
        </section>

        <div class="chat-input">
          <BuildProgress v-if="buildTaskId" :key="buildTaskId" :task-id="buildTaskId" @close="buildTaskId = null" />
          <div v-if="stage" class="stage" role="status" :title="stage">{{ stage }}</div>
          <el-input v-model="input" type="textarea" :rows="2" resize="none" maxlength="16000" placeholder="输入问题"
                    :disabled="composerDisabled" @keydown="handleComposerKeydown" />
          <div class="actions">
            <span>Enter 发送 · Shift + Enter 换行</span>
            <div class="page-actions">
              <el-button v-if="!busy && runId" :disabled="!!deciding" @click="checkRun">查询状态</el-button>
              <el-button v-if="busy || runId" :disabled="!runId || !!deciding" @click="stop">{{ plan ? '取消计划' : '停止生成' }}</el-button>
              <el-button v-if="!busy && pendingRequest && !runId" @click="send(true)">重试请求</el-button>
              <el-button v-if="!busy" type="primary" :disabled="composerDisabled || !input.trim()" @click="send(false)">发送</el-button>
            </div>
          </div>
        </div>
      </section>
    </div>
    <el-dialog v-model="operationOpen" title="我的操作记录" width="min(900px, 92vw)">
      <div class="dialog-summary"><strong>操作记录</strong><p>查看本账号提交的操作及审批、执行状态。</p></div>
      <div class="operation-filters"><el-input v-model="operationAction" placeholder="操作类型" clearable/><el-input v-model="operationStatus" placeholder="执行状态" clearable/><el-button @click="operationPage=1; loadOperations()">筛选</el-button></div>
      <el-alert v-if="operationsError" :title="operations.length ? '加载失败，当前显示上次获取的记录' : '操作记录暂不可用'" type="warning" :closable="false" />
      <el-table v-loading="operationsLoading" :data="operations" :empty-text="operationsError ? '操作记录暂不可用' : '暂无操作'">
        <el-table-column type="expand"><template #default="{ row }">
          <PlatformOperation v-if="row.platform_preview" :operation="row" />
          <p v-else>{{ row.result_summary || row.error_code || '暂无结果' }}</p>
          <el-button v-if="row.platform_preview" link @click="trackOperation(row); operationOpen = false; refreshOperation()">跟踪状态</el-button>
        </template></el-table-column>
        <el-table-column label="操作" min-width="130"><template #default="{ row }">{{ actionLabel[row.action_type] || row.action_type }}</template></el-table-column>
        <el-table-column prop="resource_name" label="资源"/><el-table-column prop="namespace" label="命名空间"/>
        <el-table-column prop="source" label="来源"/>
        <el-table-column label="审批"><template #default="{ row }">{{ statusLabel(row.approval_status) }}</template></el-table-column>
        <el-table-column label="执行状态"><template #default="{ row }">{{ statusLabel(row.execution_status) }}</template></el-table-column>
        <el-table-column prop="created_at" label="时间" min-width="160"/>
      </el-table>
      <template #footer><el-button :disabled="operationsLoading || operationPage <= 1" @click="operationPage--; loadOperations()">上一页</el-button><span> 第 {{ operationPage }} 页 </span><el-button :disabled="operationsLoading || operations.length < 20" @click="operationPage++; loadOperations()">下一页</el-button></template>
    </el-dialog>
    <el-dialog v-model="memoryOpen" title="我的记忆" width="min(700px, 92vw)">
      <div class="dialog-summary"><strong>对话记忆</strong><p>记忆只用于改善回答，不决定访问权限。</p></div>
      <el-alert v-if="memoryError" :title="memories.length ? '加载失败，当前显示上次获取的记忆' : '记忆暂不可用'" type="warning" :closable="false"><el-button text @click="openMemories">重试</el-button></el-alert>
      <el-table v-loading="memoryLoading" :data="memories" :empty-text="memoryError ? '记忆暂不可用' : '暂无记忆'"><el-table-column prop="memory_key" label="名称" /><el-table-column label="内容"><template #default="{row}">{{ JSON.stringify(row.memory_value) }}</template></el-table-column><el-table-column label="操作" width="140"><template #default="{row}"><div class="table-actions"><el-button link @click="editMemory(row)">修改</el-button><el-button link type="danger" @click="removeMemory(row)">删除</el-button></div></template></el-table-column></el-table>
    </el-dialog>
  </main>
  <KnowledgeDetail v-if="source" :id="source.doc_id" :initial-version="source.version_id" @close="source = null" />
</template>
<style scoped>
.agent-page, .chat {
  display: flex;
  flex-direction: column;
  min-height: 0;
  min-width: 0;
  overflow: hidden;
}
.agent-page { height: 100%; }
.agent-layout {
  flex: 1;
  min-height: 0;
  display: grid;
  grid-template-columns: clamp(240px, 20vw, 296px) minmax(0, 1fr);
  grid-template-rows: minmax(0, 1fr);
  gap: 0;
}
.history {
  padding: 14px;
  min-height: 0;
  border: 0;
  border-right: 1px solid var(--border);
  border-radius: 0;
  box-shadow: none;
}
.chat { border: 0; border-radius: 0; box-shadow: none; }
.chat-heading { flex:none; display:flex; align-items:center; justify-content:space-between; gap:12px; min-width:0; padding:13px var(--panel-padding); border-bottom:1px solid var(--border); }
.chat-title-row { display:flex; align-items:center; gap:10px; min-width:0; }
.chat-heading strong { display:block; overflow:hidden; text-overflow:ellipsis; white-space:nowrap; font-size:15px; }
.chat-heading span { color:var(--primary); font-size:12px; flex:none; }
.history-toggle {
  height: 28px;
  min-height: 28px;
  padding: 0 9px;
  font-size: 12px;
  flex: none;
}
.model-notice {
  flex: none;
  padding: 8px var(--panel-padding);
  background: var(--warning-soft);
  color: #9a6112;
  border-bottom: 1px solid #f7e2ba;
  font-size: 12.5px;
}
.message-list {
  flex: 1;
  min-height: 0;
  overflow-y: auto;
  overflow-anchor: none;
  overscroll-behavior: contain;
  padding: var(--panel-padding);
}
.load-older { display: flex; margin: 0 auto var(--panel-gap); }
.empty {
  display: grid;
  align-content: center;
  text-align: center;
  gap: 8px;
  height: 100%;
  color: var(--text-secondary);
}
.empty strong { font-size: 18px; color: var(--text-primary); }
.message-stack {
  display: flex;
  flex-direction: column;
  gap: var(--panel-gap);
}
.message {
  align-self: flex-start;
  max-width: 94%;
  padding: 14px 18px;
  border-radius: 16px 16px 16px 6px;
  background: var(--surface);
  border: 1px solid var(--border);
  box-shadow: 0 2px 10px -8px rgb(21 27 53 / 40%);
  overflow-wrap: anywhere;
}
.message.user {
  align-self: flex-end;
  max-width: 85%;
  background: linear-gradient(135deg, #efedff, #e6f9f5);
  border-color: #dcd8fb;
  border-radius: 16px 16px 6px 16px;
}
.message > strong { font-size: 12px; color: var(--primary); }
.user > strong { color: var(--text-secondary); }
.result-summary { margin-top: 8px; font-size: 13px; line-height: 1.65; overflow-wrap: anywhere; color: var(--el-text-color-secondary); }
.message-content { margin-top: 5px; line-height: 1.75; }
.message-content :deep(:first-child) { margin-top: 0; }
.message-content :deep(:last-child) { margin-bottom: 0; }
.message-content :deep(:is(h1,h2,h3,h4,h5,h6)) { margin: 1em 0 .5em; font-size: 1.1em; line-height: 1.5; }
.message-content :deep(h1) { font-size: 1.3em; }
.message-content :deep(:is(ul,ol)) { padding-inline-start: 1.6em; }
.message-content :deep(p) { margin: .6em 0; }
.message-content :deep(img) { max-width: 100%; height: auto; }
.message-content :deep(pre), .message-content :deep(table) {
  display: block;
  max-width: 100%;
  overflow-x: auto;
  font-size: 13px;
}
.message-time { display: block; color: var(--text-secondary); font-size: 12px; margin-top: 8px; }
.message-content :deep(pre) {
  padding: 12px;
  background: var(--track);
  border-radius: var(--el-border-radius-base);
}
.message-content :deep(table) { border-collapse: collapse; }
.message-content :deep(:is(th,td)) {
  border: 1px solid var(--border);
  text-align: left;
  padding: 6px 10px;
  min-width: 6em;
}
.message-content :deep(th) { background: var(--track); }
.plan-panel { max-height: 50%; overflow: auto; min-height: 0; }
.plan-summary { margin: 0 var(--panel-gap) 10px; padding: 12px; border: 1px solid var(--border); border-radius: var(--panel-radius); font-size: 13px; }
.plan-row { display: grid; grid-template-columns: minmax(0, 1fr) auto; gap: 4px 10px; margin-top: 8px; overflow-wrap: anywhere; }
.plan-row small { grid-column: 1 / -1; color: var(--text-secondary); }
.plan-summary p { margin: 10px 0 0; color: var(--text-secondary); }
.approval-card {
  display: flex;
  flex-direction: column;
  min-height: 0;
  margin: 0 var(--panel-gap) var(--panel-gap);
  padding: 12px;
  background: var(--warning-soft);
  border: 1px solid var(--el-color-warning-light-7);
  border-radius: var(--panel-radius);
  font-size: 13px;
}
.approval-details { overflow: auto; overflow-wrap: anywhere; line-height: 1.6; }
.approval-details p, .approval-details dl { margin: 6px 0 0; }
.approval-details dl { display: grid; grid-template-columns: max-content minmax(0, 1fr); gap: 4px 12px; }
.approval-details dt { color: var(--text-secondary); }
.approval-details dd { margin: 0; }
.approval-actions, .actions {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-top: 10px;
  color: var(--text-secondary);
  font-size: 12px;
}
.approval-actions span, .actions span { margin-right: auto; }
.approval-actions .el-button + .el-button { margin-left: 0; }
.chat-input {
  flex: none;
  padding: var(--panel-gap) var(--panel-padding);
  border-top: 1px solid var(--border);
  background: var(--surface);
}
.stage {
  width: fit-content;
  max-width: 100%;
  border-radius: 6px;
  color: var(--primary);
  background: var(--primary-soft);
  padding: 4px 9px;
  margin-bottom: 8px;
  font-size: 12px;
  white-space: nowrap;
  text-overflow: ellipsis;
  overflow: hidden;
}
.chat-input :deep(.el-textarea__inner) { padding: 10px 12px; }
.actions { flex-wrap: wrap; }
.actions .page-actions { margin-left: auto; justify-content: flex-end; }
.operation-filters { display: flex; flex-wrap: wrap; gap: 10px; margin-bottom: var(--panel-gap); }
.dialog-summary { padding:14px; margin-bottom:16px; border:1px solid var(--border); border-radius:10px; background:var(--surface-muted); }
.dialog-summary p { margin:6px 0 0; color:var(--text-secondary); font-size:12px; line-height:1.6; }
.operation-filters .el-input { flex: 1 1 120px; }
@media (max-width: 1024px) {
  .agent-layout { grid-template-columns: minmax(0, 1fr); }
}
@media (max-width: 767px), (max-height: 600px) {
  .page-actions .el-button:not(.is-link,.is-text), .approval-actions .el-button {
    padding-inline: 10px;
    min-height: 32px;
    font-size: 13px;
  }
  .message { max-width: 100%; padding: 10px 12px; }
  .approval-card { margin: 0 8px 8px; padding: 8px; }
  .chat-input { padding: 10px; }
  .chat-heading { padding: 10px 12px; }
  .message-list { padding: 12px; }
}
@media (max-height: 540px) {
  .chat-input { padding-block: 5px; }
  .chat-input :deep(.el-textarea__inner) { height: 34px; padding-block: 5px; }
  .actions, .approval-actions { margin-top: 4px; }
  .stage { margin-bottom: 4px; }
  .plan-panel { max-height: 48%; }
}
</style>
