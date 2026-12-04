const labels = { deleting: '删除中', cleanup_pending: '清理待重试', starting: '启动中', stopping: '停止中', restarting: '重启中' }
export const isTransitioning = row => row.creation_status === 'provisioning' || ['starting', 'stopping', 'restarting', 'deleting', 'cleanup_pending'].includes(row.operation_status)
export function instanceState(row) {
  if (['deleting', 'cleanup_pending'].includes(row.operation_status)) return labels[row.operation_status]
  if (row.creation_status === 'provisioning') return '创建中'
  if (row.creation_status === 'failed') return '创建失败'
  if (labels[row.operation_status]) return labels[row.operation_status]
  if (row.desired_state === 'stopped') return '已停止'
  if (row.desired_state === 'running' && row.pod_ready) return '运行中'
  return [row.pod_phase || 'Unknown', row.container_waiting_reason].filter(Boolean).join(' · ')
}
