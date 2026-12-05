<script setup>
import { nextTick, onMounted, onUnmounted, ref } from 'vue'
import { Terminal } from '@xterm/xterm'
import { FitAddon } from '@xterm/addon-fit'
import '@xterm/xterm/css/xterm.css'
import { terminalUrl } from '../utils/terminal'

const props = defineProps({ instanceId: { type: Number, required: true } })
const container = ref(null), status = ref('连接中'), connected = ref(false)
let terminal, fit, socket, observer, inputSubscription, disposed = false

function resize() {
  if (!terminal || !container.value || !container.value.clientWidth || !container.value.clientHeight) return
  try {
    fit.fit()
    if (connected.value && socket?.readyState === WebSocket.OPEN) socket.send(JSON.stringify({ type: 'resize', cols: terminal.cols, rows: terminal.rows }))
  } catch { /* Dialog can be hidden while its transition is running. */ }
}
function connect() {
  if (socket) { socket.onclose = null; socket.close() }
  terminal.reset()
  connected.value = false
  status.value = '连接中'
  const current = new WebSocket(terminalUrl(window.location, props.instanceId))
  socket = current
  current.onopen = () => {
    if (disposed || socket !== current) return
    const token = sessionStorage.getItem('mini-paas-token')
    if (!token) { status.value = '请重新登录'; current.close(); return }
    status.value = '认证中'
    current.send(JSON.stringify({ type: 'auth', token }))
  }
  current.onmessage = event => {
    if (disposed || socket !== current) return
    let message
    try { message = JSON.parse(event.data) } catch { status.value = '连接失败'; current.close(); return }
    if (message.type === 'ready') { connected.value = true; status.value = '已连接'; resize(); terminal.focus() }
    else if (message.type === 'output' && typeof message.data === 'string') terminal.write(message.data)
    else if (message.type === 'error') { status.value = message.message || '连接失败'; connected.value = false }
  }
  current.onerror = () => { if (socket === current) { status.value = '连接失败'; connected.value = false } }
  current.onclose = event => {
    if (socket !== current || disposed) return
    connected.value = false
    if (status.value === '认证中' || status.value === '连接中') status.value = event.code === 4401 ? '认证失败或实例不可用' : '连接失败'
    else if (status.value === '已连接') status.value = '已断开'
  }
}
onMounted(async () => {
  terminal = new Terminal({ cursorBlink: true, convertEol: false, scrollback: 5000 })
  fit = new FitAddon(); terminal.loadAddon(fit); terminal.open(container.value)
  inputSubscription = terminal.onData(data => { if (connected.value && socket?.readyState === WebSocket.OPEN) socket.send(JSON.stringify({ type: 'input', data })) })
  observer = new ResizeObserver(resize); observer.observe(container.value)
  window.addEventListener('resize', resize)
  await nextTick(); resize(); connect()
})
onUnmounted(() => {
  disposed = true; connected.value = false
  window.removeEventListener('resize', resize); observer?.disconnect(); inputSubscription?.dispose()
  if (socket) { socket.onclose = null; socket.close() }
  terminal?.dispose()
})
</script>

<template>
  <div class="terminal-header"><span>终端状态：{{ status }}</span><el-button v-if="!connected && status !== '连接中' && status !== '认证中'" @click="connect">重新连接</el-button></div>
  <div ref="container" class="terminal-screen" />
  <p>断开后重新连接会创建新的 Shell，会话状态不会恢复。</p>
</template>
<style scoped>
.terminal-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin-bottom: 8px;
}
.terminal-screen {
  height: 55vh;
  min-height: 260px;
  padding: 8px;
  background: #000;
}
@media (max-width: 767px) {
  .terminal-screen {
    min-height: 0;
  }
}
</style>
