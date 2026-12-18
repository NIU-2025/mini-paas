export const itemLabels = {
  planned: '等待前置操作', preparing: '预检查中', awaiting_approval: '等待审批', approved: '已确认',
  executing: '执行中', waiting_external: '等待外部确认', succeeded: '已成功', failed: '失败',
  rejected: '已拒绝', expired: '已过期', blocked: '已阻断', unknown: '结果待确认', cancelled: '已取消',
}

const terminal = new Set(['succeeded', 'failed', 'rejected', 'expired', 'blocked', 'unknown', 'cancelled'])
export const completedCount = plan => plan.items.filter(item => terminal.has(item.status)).length
export const activeRun = status => ['queued', 'running', 'preparing_approval', 'awaiting_approval', 'resume_pending', 'waiting_external'].includes(status)

export function pendingCards(run) {
  if (run.status !== 'awaiting_approval') return []
  if (!run.operation_plan) return run.operation?.approval_status === 'pending' ? [run.operation] : []
  if (run.operation_plan.status !== 'awaiting_approval') return []
  return run.operation_plan.items
    .filter(item => item.status === 'awaiting_approval' && item.operation?.approval_status === 'pending')
    .map(item => item.operation)
}
