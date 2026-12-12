<script setup>
import { onMounted, onUnmounted, ref } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { marked } from 'marked'
import DOMPurify from 'dompurify'
import * as agent from '../api/agent'

const conversations = ref([]), current = ref(null), messages = ref([]), input = ref('')
const hasOlder = ref(false)
const busy = ref(false), runId = ref(null), stage = ref(''), memories = ref([]), memoryOpen = ref(false)
const pendingRequest = ref(null)
const operationOpen = ref(false), operations = ref([]), operationPage = ref(1)
const operationAction = ref(''), operationStatus = ref(''), approval = ref(null), deciding = ref(false), now = ref(Date.now())
let timer, statusRequest = 0, checking = false
const runLabels = { queued: '排队中', running: '执行中', preparing_approval: '准备确认', awaiting_approval: '等待确认', resume_pending: '等待恢复', succeeded: '已完成', failed: '失败', cancelled: '已取消', interrupted: '已中断' }
const actionLabel = { create: '创建', start: '启动', stop: '停止', restart: '重启', delete: '删除' }
const previewLabel = { instance_id: '实例 ID', name: '名称', image_id: '镜像 ID', image_ref: '镜像', cpu_millicores: 'CPU (m)', memory_mib: '内存 (MiB)', storage_gib: '磁盘 (GiB)', ssh_enabled: '启用 SSH' }
const expiryTime = value => value ? Date.parse(/[zZ]|[+-]\d\d:\d\d$/.test(value) ? value : value + 'Z') : 0
const remaining = value => Math.max(0, Math.ceil((expiryTime(value) - now.value) / 1000))
async function loadOperations() {
  try { operations.value = (await agent.operationAudits({ page: operationPage.value, page_size: 20, action: operationAction.value || undefined, status: operationStatus.value || undefined })).items; operationOpen.value = true }
  catch { ElMessage.error('无法加载操作记录') }
}
const html = text => DOMPurify.sanitize(marked.parse(text || '', { breaks: true }))
async function refresh() { conversations.value = await agent.listConversations() }
async function select(item) {
  if (busy.value) return
  statusRequest++
  pendingRequest.value = null
  approval.value = null
  runId.value = item.active_run_id || null
  stage.value = ''
  current.value = item
  const loaded = await agent.listMessages(item.id)
  if (current.value?.id !== item.id) return
  messages.value = loaded
  hasOlder.value = messages.value.length === 100
  if (runId.value) await checkRun()
}
async function loadOlder() {
  const before = messages.value[0]?.sequence_no
  if (!before || !current.value) return
  const conversationId = current.value.id
  const older = await agent.listMessages(conversationId, before)
  if (current.value?.id !== conversationId) return
  messages.value = [...older, ...messages.value]
  hasOlder.value = older.length === 100
}
async function create() {
  if (busy.value) return
  const item = await agent.createConversation('新对话')
  await refresh(); await select(item)
}
async function rename(item) {
  const { value } = await ElMessageBox.prompt('输入新标题', '修改标题', { inputValue: item.title, inputValidator: v => !!v?.trim() })
  await agent.updateConversation(item.id, { title: value.trim() }); await refresh()
  if (current.value?.id === item.id) current.value.title = value.trim()
}
async function remove(item) {
  await ElMessageBox.confirm('删除后聊天记录将被清除。', '删除对话', { type: 'warning' })
  await agent.deleteConversation(item.id)
  if (current.value?.id === item.id) { current.value = null; messages.value = []; hasOlder.value = false; runId.value = null; approval.value = null; stage.value = '' }
  await refresh()
}
function requestId() {
  if (crypto.randomUUID) return crypto.randomUUID()
  const bytes = crypto.getRandomValues(new Uint8Array(16)); bytes[6] = (bytes[6] & 15) | 64; bytes[8] = (bytes[8] & 63) | 128
  const h = Array.from(bytes, x => x.toString(16).padStart(2, '0')).join('')
  return `${h.slice(0, 8)}-${h.slice(8, 12)}-${h.slice(12, 16)}-${h.slice(16, 20)}-${h.slice(20)}`
}
async function send(retry = false) {
  const text = retry ? pendingRequest.value?.message : input.value.trim()
  if (!text || busy.value) return
  try {
    if (!current.value) await create()
    const id = current.value.id
    if (!retry) messages.value.push({ role: 'user', content: text }, { role: 'assistant', content: '' })
    const answer = messages.value[messages.value.length - 1]
    if (retry) answer.content = ''
    input.value = ''; busy.value = true; runId.value = null; stage.value = '正在连接'
    if (!retry) pendingRequest.value = { request_id: requestId(), message: text }
    let terminalEvent = false, existingRun = false
    await agent.chat(id, pendingRequest.value, ({ event, data }) => {
      if (event === 'run_started') runId.value = data.run_id
      if (event === 'status') stage.value = data.message
      if (event === 'tool_started') stage.value = `正在查询：${data.tool}`
      if (event === 'tool_completed') stage.value = `查询完成：${data.tool}`
      if (event === 'tool_failed') stage.value = `查询失败：${data.tool}`
      if (event === 'message_delta') answer.content += data.content
      if (event === 'run_cancelled') { terminalEvent = true; stage.value = '已取消'; runId.value = null; pendingRequest.value = null }
      if (event === 'run_completed') { terminalEvent = true; stage.value = '已完成'; runId.value = null; pendingRequest.value = null }
      if (event === 'error') { terminalEvent = true; stage.value = data.message; runId.value = null; pendingRequest.value = null; ElMessage.error(data.message) }
      if (event === 'approval_required') { terminalEvent = true; approval.value = data; runId.value = data.run_id; pendingRequest.value = null; stage.value = '等待确认' }
      if (event === 'existing_run') { existingRun = true; runId.value = data.run_id; stage.value = `任务状态：${data.status}` }
    })
    if (existingRun) await checkRun()
    else if (!terminalEvent) stage.value = '连接已中断，任务可能仍在执行，请查询状态或重试请求'
    await refresh()
  } catch (error) { stage.value = '连接中断，任务可能仍在执行，请刷新对话或查询状态'; ElMessage.error(error.message || '请求失败') }
  finally { busy.value = false }
}
async function stop() {
  if (!runId.value) return
  await agent.cancelRun(runId.value); stage.value = '已请求停止，正在等待当前操作结束'
}
async function checkRun() {
  if (!runId.value || !current.value || checking) return
  checking = true
  try {
  const id = runId.value, conversationId = current.value.id, request = statusRequest
  const run = await agent.getRun(id)
  if (request !== statusRequest || runId.value !== id || current.value?.id !== conversationId) return
  stage.value = `任务状态：${runLabels[run.status] || run.status}`
  approval.value = run.status === 'awaiting_approval' && run.operation?.approval_status === 'pending' ? run.operation : null
  if (!['queued', 'running', 'preparing_approval', 'awaiting_approval', 'resume_pending'].includes(run.status)) {
    runId.value = null; pendingRequest.value = null; approval.value = null
    const loaded = await agent.listMessages(conversationId)
    if (current.value?.id !== conversationId) return
    messages.value = loaded
    hasOlder.value = messages.value.length === 100
    await refresh()
  }
  } finally { checking = false }
}
async function decide(decision) {
  if (!approval.value || deciding.value || remaining(approval.value.expires_at) <= 0) return
  deciding.value = true
  statusRequest++
  const operationId = approval.value.operation_id, conversationId = current.value?.id
  try {
    await agent.decideOperation(operationId, decision)
    statusRequest++
    if (current.value?.id !== conversationId) return
    approval.value = null; stage.value = '决定已提交，正在恢复任务'
    await checkRun()
  } catch (error) { ElMessage.error(typeof error.response?.data?.detail === 'string' ? error.response.data.detail : '提交决定失败，请刷新状态后重试'); if (current.value?.id === conversationId) await checkRun() }
  finally { deciding.value = false }
}
async function openMemories() { memories.value = await agent.listMemories(); memoryOpen.value = true }
async function editMemory(item) {
  const { value } = await ElMessageBox.prompt('输入记忆内容（JSON）', '修改记忆', { inputValue: JSON.stringify(item.memory_value) })
  let parsed
  try { parsed = JSON.parse(value) } catch { ElMessage.error('JSON 格式无效'); return }
  await agent.updateMemory(item.id, parsed); memories.value = await agent.listMemories()
}
async function removeMemory(item) {
  await ElMessageBox.confirm('删除后该记忆不会再次用于对话。', '删除记忆', { type: 'warning' })
  await agent.deleteMemory(item.id); memories.value = await agent.listMemories()
}
onMounted(async () => { try { await refresh() } catch { ElMessage.error('无法加载对话') }; timer = setInterval(() => { now.value = Date.now(); if (!busy.value && runId.value) checkRun().catch(() => {}) }, 3000) })
onUnmounted(() => clearInterval(timer))
</script>
<template>
  <main>
    <div class="page-heading"><div><h1>AI 助手</h1><p>通过自然语言查询工作空间和平台状态。</p></div><div><el-button @click="operationPage=1; loadOperations()">操作记录</el-button><el-button @click="openMemories">管理记忆</el-button></div></div>
    <div class="agent-layout">
      <aside class="panel conversations">
        <el-button type="primary" :disabled="busy" @click="create">新建对话</el-button>
        <div v-for="item in conversations" :key="item.id" class="conversation" :class="{selected: current?.id === item.id}">
          <button class="conversation-title" :disabled="busy" @click="select(item)">{{ item.title }}</button>
          <el-dropdown trigger="click" :disabled="busy"><button class="more" aria-label="对话操作">⋯</button><template #dropdown><el-dropdown-menu>
            <el-dropdown-item @click="rename(item)">重命名</el-dropdown-item><el-dropdown-item @click="remove(item)">删除</el-dropdown-item>
          </el-dropdown-menu></template></el-dropdown>
        </div>
      </aside>
      <section class="panel chat" aria-label="助手对话">
        <div class="message-list" aria-live="polite">
          <el-button v-if="hasOlder" text @click="loadOlder">加载更早消息</el-button>
          <div v-if="!messages.length" class="empty">询问实例、资源配额或集群状态。</div>
          <article v-for="(message, index) in messages" :key="index" class="message" :class="message.role">
            <strong>{{ message.role === 'user' ? '我' : 'AI 助手' }}</strong>
            <div class="message-content" v-html="html(message.content)"></div>
          </article>
        </div>
        <div v-if="approval" class="approval-card" role="region" aria-label="操作确认">
          <strong>请确认操作：{{ actionLabel[approval.action_type] || approval.action_type }}</strong>
          <p>实例：{{ approval.resource_name }}　工作空间：{{ approval.namespace }}</p>
          <dl v-if="approval.preview"><template v-for="(value, key) in approval.preview" :key="key"><template v-if="previewLabel[key]"><dt>{{ previewLabel[key] }}</dt><dd>{{ typeof value === 'boolean' ? (value ? '是' : '否') : value }}</dd></template></template></dl>
          <p v-if="approval.preview?.image">镜像：{{ approval.preview.image.display_name || approval.preview.image.image_id }}（{{ approval.preview.image.image_ref }}）；支持 SSH：{{ approval.preview.image.ssh_supported ? '是' : '否' }}</p>
          <p v-if="approval.action_type === 'delete'">删除将清理实例工作空间及持久化数据。</p>
          <p v-if="remaining(approval.expires_at) > 0">有效期剩余：{{ remaining(approval.expires_at) }} 秒</p><p v-else>该申请已到期，正在等待状态更新。</p>
          <el-button type="primary" :loading="deciding" :disabled="remaining(approval.expires_at) <= 0" @click="decide('approved')">确认</el-button>
          <el-button :disabled="deciding || remaining(approval.expires_at) <= 0" @click="decide('rejected')">拒绝</el-button>
        </div>
        <div class="chat-input"><div v-if="stage" class="stage">{{ stage }}</div>
          <el-input v-model="input" type="textarea" :rows="3" maxlength="16000" placeholder="输入问题" :disabled="busy || !!runId" @keydown.ctrl.enter.prevent="send(false)" />
          <div class="actions"><span>Ctrl + Enter 发送</span><div><el-button v-if="!busy && runId" @click="checkRun">查询状态</el-button><el-button v-if="busy || runId" :disabled="!runId" @click="stop">停止生成</el-button><el-button v-if="!busy && pendingRequest && !runId" @click="send(true)">重试请求</el-button><el-button v-if="!busy" type="primary" :disabled="!!runId || !input.trim()" @click="send(false)">发送</el-button></div></div>
        </div>
      </section>
    </div>
    <el-dialog v-model="operationOpen" title="我的操作记录" width="min(900px, 92vw)">
      <div class="operation-filters"><el-input v-model="operationAction" placeholder="操作类型" clearable/><el-input v-model="operationStatus" placeholder="执行状态" clearable/><el-button @click="operationPage=1; loadOperations()">筛选</el-button></div>
      <el-table :data="operations" empty-text="暂无操作"><el-table-column prop="action_type" label="操作"/><el-table-column prop="resource_name" label="实例"/><el-table-column prop="source" label="来源"/><el-table-column prop="approval_status" label="审批"/><el-table-column prop="execution_status" label="执行状态"/><el-table-column prop="created_at" label="时间" min-width="160"/></el-table>
      <el-button :disabled="operationPage <= 1" @click="operationPage--; loadOperations()">上一页</el-button><span> 第 {{ operationPage }} 页 </span><el-button :disabled="operations.length < 20" @click="operationPage++; loadOperations()">下一页</el-button>
    </el-dialog>
    <el-dialog v-model="memoryOpen" title="我的记忆" width="min(700px, 92vw)">
      <p>记忆只用于改善回答，不决定访问权限。</p>
      <el-table :data="memories" empty-text="暂无记忆"><el-table-column prop="memory_key" label="名称" /><el-table-column label="内容"><template #default="{row}">{{ JSON.stringify(row.memory_value) }}</template></el-table-column><el-table-column label="操作" width="140"><template #default="{row}"><el-button link @click="editMemory(row)">修改</el-button><el-button link type="danger" @click="removeMemory(row)">删除</el-button></template></el-table-column></el-table>
    </el-dialog>
  </main>
</template>
<style scoped>
.approval-card{margin:0 24px 16px;padding:16px;border:1px solid #e6a23c;border-radius:8px;background:#fdf6ec}.approval-card dl{display:grid;grid-template-columns:max-content 1fr;gap:4px 12px}.approval-card dd{margin:0;overflow-wrap:anywhere}.operation-filters{display:flex;gap:10px;margin-bottom:16px}.agent-layout{display:grid;grid-template-columns:230px minmax(0,1fr);gap:16px;min-height:600px}.panel{background:white;border:1px solid var(--border);border-radius:10px}.conversations{padding:16px}.conversations>.el-button{width:100%;margin-bottom:15px}.conversation{display:flex;align-items:center;border-radius:7px}.conversation.selected{background:#edf3ff}.conversation-title{overflow:hidden;text-overflow:ellipsis;white-space:nowrap;flex:1;text-align:left;border:0;background:none;padding:12px;cursor:pointer;color:var(--text-primary)}.more{border:0;background:none;padding:8px;cursor:pointer}.chat{display:flex;flex-direction:column;min-width:0}.message-list{flex:1;min-height:400px;max-height:65vh;overflow:auto;padding:24px}.empty{color:var(--text-secondary);text-align:center;margin:100px 0}.message{padding:12px 16px;margin:12px 0;border-radius:9px;background:#f6f8fb;overflow-wrap:anywhere}.message.user{background:#edf3ff}.message strong{font-size:12px}.message-content{font-size:14px;line-height:1.7}.message-content :deep(pre){overflow:auto;padding:12px;background:#edf0f5;border-radius:5px}.chat-input{border-top:1px solid var(--border);padding:16px}.actions{display:flex;align-items:center;justify-content:space-between;margin-top:10px;color:var(--text-secondary);font-size:12px}.stage{font-size:12px;color:var(--text-secondary);margin-bottom:8px}@media(max-width:767px){.approval-card{margin:0 24px 16px;padding:16px;border:1px solid #e6a23c;border-radius:8px;background:#fdf6ec}.approval-card dl{display:grid;grid-template-columns:max-content 1fr;gap:4px 12px}.approval-card dd{margin:0;overflow-wrap:anywhere}.operation-filters{display:flex;gap:10px;margin-bottom:16px}.agent-layout{grid-template-columns:1fr}.conversations{max-height:180px;overflow:auto}.message-list{min-height:300px}}
</style>
