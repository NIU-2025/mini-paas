export const actionLabel = {
  image_build: '构建镜像', create: '创建', start: '启动', stop: '停止', restart: '重启', delete: '删除',
  recreate: '重建实例',
  controller_image: '更新容器镜像', controller_resources: '调整容器资源', deployment_scale: '调整副本数',
  cronjob_schedule: '修改调度时间', cronjob_suspend: '暂停或恢复调度', platform_pod_delete: '删除异常平台 Pod',
  update: '修改配置', patch: '修改配置',
}

const labels = {
  pending: '等待处理', not_started: '未开始', approved: '已批准', rejected: '已拒绝', expired: '已过期',
  awaiting_approval: '等待审批', accepted: '已受理', completed: '已核验完成', unknown: '待核验',
  manual_attention: '需人工核验', executing: '执行中', started: '已开始', updating: '等待收敛',
  succeeded: '成功', failed: '失败', timed_out: '超时', blocked: '已阻断', cancelled: '已取消',
  denied: '拒绝', allowed: '允许', not_required: '无需审批',
}
export const statusLabel = value => labels[value] || value || '—'

export function statusRetryDelay(failures, interval = 3000) {
  return failures >= 8 ? null : Math.min(60000, interval * 2 ** failures)
}

export function attemptLabel(row) {
  if (row.execution_status !== 'succeeded') return statusLabel(row.execution_status)
  if (row.risk_level === 'readonly') return '查询成功'
  if (row.tool_name === 'plan_instance_operations') return '已生成计划'
  if (!row.operation_id) return '无需提交'
  return '调用成功，见业务结果'
}
