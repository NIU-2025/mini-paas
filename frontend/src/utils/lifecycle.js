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

// Keep the badge colour and overview counts tied to the same lifecycle precedence.
export function instancePresentation(row) {
  const text = instanceState(row)
  if (['删除中', '清理待重试'].includes(text)) return { text, tone: 'warning', category: null }
  if (['创建中', '启动中', '停止中', '重启中'].includes(text)) return { text, tone: 'processing', category: null }
  if (text === '创建失败') return { text, tone: 'danger', category: 'error' }
  if (text === '已停止') return { text, tone: 'neutral', category: 'stopped' }
  if (text === '运行中') return { text, tone: 'success', category: 'running' }
  if (row.pod_phase === 'Failed' || /CrashLoopBackOff|ImagePullBackOff|ErrImagePull|Error/i.test(row.container_waiting_reason || '')) {
    return { text, tone: 'danger', category: 'error' }
  }
  if (row.pod_phase === 'Pending') return { text, tone: 'warning', category: null }
  return { text, tone: 'neutral', category: null }
}

export const instanceFilter = value => ['running', 'stopped', 'error'].includes(value) ? value : 'all'
export const filterInstances = (rows, value) => {
  const category = instanceFilter(value)
  return category === 'all' ? rows : rows.filter(row => instancePresentation(row).category === category)
}
