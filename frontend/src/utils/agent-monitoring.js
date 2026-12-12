const traceNames = {
  agent_run: '助手执行流程',
  load_context: '整理对话信息',
  model_call: '大模型生成回答',
  tool_dispatch: '查询平台数据',
}
const traceTypes = { GENERATION: '模型调用', SPAN: '执行步骤' }
const runStatuses = {
  queued: '排队中', running: '运行中', preparing_approval: '准备审批',
  awaiting_approval: '等待确认', resume_pending: '等待恢复', succeeded: '已成功',
  failed: '失败', cancelled: '已取消', interrupted: '已中断',
}

export const traceName = name => Object.hasOwn(traceNames, name) ? traceNames[name] : '其他处理步骤'
export const traceType = type => Object.hasOwn(traceTypes, type) ? traceTypes[type] : '其他类型'
export const runStatus = status => Object.hasOwn(runStatuses, status) ? runStatuses[status] : '未知状态'
export const runSequence = index => `第 ${index + 1} 次`

export function formatSeconds(value) {
  if (value == null || value === '' || typeof value === 'boolean') return '-'
  const seconds = Number(value)
  if (!Number.isFinite(seconds) || seconds < 0) return '-'
  return `${Number(seconds.toFixed(3))} 秒`
}

export function formatRunTime(value) {
  if (typeof value !== 'string' || !value.trim()) return '-'
  const text = value.trim()
  const utc = /(?:Z|[+-]\d{2}:?\d{2})$/i.test(text) ? text : `${text}Z`
  const date = new Date(utc)
  if (Number.isNaN(date.getTime())) return '-'
  const parts = new Intl.DateTimeFormat('en-GB', {
    timeZone: 'Asia/Shanghai', year: 'numeric', month: '2-digit', day: '2-digit',
    hour: '2-digit', minute: '2-digit', second: '2-digit', hourCycle: 'h23',
  }).formatToParts(date)
  const fields = Object.fromEntries(parts.map(part => [part.type, part.value]))
  return `${fields.year}-${fields.month}-${fields.day} ${fields.hour}:${fields.minute}:${fields.second}`
}

export function traceCost(observation, formatCost) {
  if (observation.type !== 'GENERATION') return '-'
  if (observation.totalCost == null || observation.totalCost === '') return '暂不可用'
  const result = formatCost(observation.totalCost)
  return result === '未知' ? '暂不可用' : result
}
