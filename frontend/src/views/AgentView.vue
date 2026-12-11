<script setup>
import { onMounted, ref } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { marked } from 'marked'
import DOMPurify from 'dompurify'
import * as agent from '../api/agent'

const conversations = ref([]), current = ref(null), messages = ref([]), input = ref('')
const hasOlder = ref(false)
const busy = ref(false), runId = ref(null), stage = ref(''), memories = ref([]), memoryOpen = ref(false)
const pendingRequest = ref(null)
const html = text => DOMPurify.sanitize(marked.parse(text || '', { breaks: true }))
async function refresh() { conversations.value = await agent.listConversations() }
async function select(item) {
  if (busy.value || runId.value) return
  pendingRequest.value = null
  current.value = item
  messages.value = await agent.listMessages(item.id)
  hasOlder.value = messages.value.length === 100
}
async function loadOlder() {
  const before = messages.value[0]?.sequence_no
  if (!before || !current.value) return
  const older = await agent.listMessages(current.value.id, before)
  messages.value = [...older, ...messages.value]
  hasOlder.value = older.length === 100
}
async function create() {
  if (busy.value || runId.value) return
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
  if (current.value?.id === item.id) { current.value = null; messages.value = []; hasOlder.value = false }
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
  if (!runId.value) return
  const run = await agent.getRun(runId.value)
  stage.value = `任务状态：${run.status}`
  if (!['queued', 'running'].includes(run.status)) {
    runId.value = null; pendingRequest.value = null
    if (current.value) {
      messages.value = await agent.listMessages(current.value.id)
      hasOlder.value = messages.value.length === 100
    }
  }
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
onMounted(async () => { try { await refresh() } catch { ElMessage.error('无法加载对话') } })
</script>
<template>
  <main>
    <div class="page-heading"><div><h1>AI 助手</h1><p>通过自然语言查询工作空间和平台状态。</p></div><el-button @click="openMemories">管理记忆</el-button></div>
    <div class="agent-layout">
      <aside class="panel conversations">
        <el-button type="primary" :disabled="busy || !!runId" @click="create">新建对话</el-button>
        <div v-for="item in conversations" :key="item.id" class="conversation" :class="{selected: current?.id === item.id}">
          <button class="conversation-title" :disabled="busy || !!runId" @click="select(item)">{{ item.title }}</button>
          <el-dropdown trigger="click" :disabled="busy || !!runId"><button class="more" aria-label="对话操作">⋯</button><template #dropdown><el-dropdown-menu>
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
        <div class="chat-input"><div v-if="stage" class="stage">{{ stage }}</div>
          <el-input v-model="input" type="textarea" :rows="3" maxlength="16000" placeholder="输入问题" :disabled="busy || !!runId" @keydown.ctrl.enter.prevent="send(false)" />
          <div class="actions"><span>Ctrl + Enter 发送</span><div><el-button v-if="!busy && runId" @click="checkRun">查询状态</el-button><el-button v-if="busy || runId" :disabled="!runId" @click="stop">停止生成</el-button><el-button v-if="!busy && pendingRequest && !runId" @click="send(true)">重试请求</el-button><el-button v-if="!busy" type="primary" :disabled="!!runId || !input.trim()" @click="send(false)">发送</el-button></div></div>
        </div>
      </section>
    </div>
    <el-dialog v-model="memoryOpen" title="我的记忆" width="min(700px, 92vw)">
      <p>记忆只用于改善回答，不决定访问权限。</p>
      <el-table :data="memories" empty-text="暂无记忆"><el-table-column prop="memory_key" label="名称" /><el-table-column label="内容"><template #default="{row}">{{ JSON.stringify(row.memory_value) }}</template></el-table-column><el-table-column label="操作" width="140"><template #default="{row}"><el-button link @click="editMemory(row)">修改</el-button><el-button link type="danger" @click="removeMemory(row)">删除</el-button></template></el-table-column></el-table>
    </el-dialog>
  </main>
</template>
<style scoped>
.agent-layout{display:grid;grid-template-columns:230px minmax(0,1fr);gap:16px;min-height:600px}.panel{background:white;border:1px solid var(--border);border-radius:10px}.conversations{padding:16px}.conversations>.el-button{width:100%;margin-bottom:15px}.conversation{display:flex;align-items:center;border-radius:7px}.conversation.selected{background:#edf3ff}.conversation-title{overflow:hidden;text-overflow:ellipsis;white-space:nowrap;flex:1;text-align:left;border:0;background:none;padding:12px;cursor:pointer;color:var(--text-primary)}.more{border:0;background:none;padding:8px;cursor:pointer}.chat{display:flex;flex-direction:column;min-width:0}.message-list{flex:1;min-height:400px;max-height:65vh;overflow:auto;padding:24px}.empty{color:var(--text-secondary);text-align:center;margin:100px 0}.message{padding:12px 16px;margin:12px 0;border-radius:9px;background:#f6f8fb;overflow-wrap:anywhere}.message.user{background:#edf3ff}.message strong{font-size:12px}.message-content{font-size:14px;line-height:1.7}.message-content :deep(pre){overflow:auto;padding:12px;background:#edf0f5;border-radius:5px}.chat-input{border-top:1px solid var(--border);padding:16px}.actions{display:flex;align-items:center;justify-content:space-between;margin-top:10px;color:var(--text-secondary);font-size:12px}.stage{font-size:12px;color:var(--text-secondary);margin-bottom:8px}@media(max-width:767px){.agent-layout{grid-template-columns:1fr}.conversations{max-height:180px;overflow:auto}.message-list{min-height:300px}}
</style>
