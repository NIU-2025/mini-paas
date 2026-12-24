<script setup>
import { canOpenTerminal } from '../utils/terminal'
defineProps({ row: { type: Object, required: true }, busy: { type: Boolean, default: false } })
const emit = defineEmits(['detail', 'action', 'logs', 'recreate', 'terminal', 'ssh'])
function command(value) {
  if (value === 'detail' || value === 'logs' || value === 'recreate' || value === 'ssh') emit(value)
  else emit('action', value)
}
</script>
<template>
  <div class="instance-actions">
    <el-button link type="primary" :disabled="busy || !canOpenTerminal(row)" @click="emit('terminal')">终端</el-button>
    <el-button v-if="row.ssh_enabled" link type="primary" :disabled="busy || !canOpenTerminal(row)" @click="emit('ssh')">SSH连接</el-button>
    <el-button v-if="row.creation_status === 'created' && row.desired_state === 'stopped' && row.operation_status === 'idle'" link type="primary" :disabled="busy" @click="emit('action', 'start')">启动</el-button>
    <el-button link type="primary" :disabled="busy || row.creation_status !== 'created' || row.desired_state !== 'running' || row.operation_status !== 'idle'" @click="emit('action', 'stop')">停止</el-button>
    <el-button link type="primary" :disabled="busy || !canOpenTerminal(row)" @click="emit('action', 'restart')">重启</el-button>
    <el-button link type="danger" :disabled="busy || row.operation_status === 'deleting' || (row.operation_status === 'cleanup_pending' && row.cleanup_action === 'user_delete')" @click="emit('action', 'delete')">删除</el-button>
    <el-button v-if="row.creation_status === 'failed' && row.operation_status === 'idle'" link type="primary" :disabled="busy" @click="emit('recreate')">重新创建</el-button>
    <el-dropdown trigger="click" @command="command">
      <el-button link>更多 <span aria-hidden="true">⌄</span>
      </el-button>
      <template #dropdown>
        <el-dropdown-menu>
          <el-dropdown-item command="detail">查看详情</el-dropdown-item>
          <el-dropdown-item v-if="row.pod_name" command="logs">查看日志</el-dropdown-item>
        </el-dropdown-menu>
      </template>
    </el-dropdown>
  </div>
</template>
<style scoped>
.instance-actions {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 6px;
}
.instance-actions .el-button+.el-button {
  margin-left: 0;
}
.instance-actions :deep(.el-button.is-disabled) {
  opacity: .5;
}
.instance-actions :deep(.el-button--danger.is-link) {
  color: var(--danger);
  background: var(--danger-soft);
  border-color: rgb(224 79 95 / 22%);
}
</style>
