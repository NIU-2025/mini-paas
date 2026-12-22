const traceNames = {
  agent_run: '助手执行流程',
  load_context: '整理对话信息',
  model_call: '大模型生成回答',
  prompt_router: '识别请求意图',
  tool_dispatch: '查询平台数据',
}
const traceTypes = { GENERATION: '模型调用', SPAN: '执行步骤' }
const runStatuses = {
  queued: '排队中', running: '运行中', preparing_approval: '准备审批',
  awaiting_approval: '等待确认', resume_pending: '等待恢复', succeeded: '已成功',
  partial: '部分完成', waiting_external: '等待外部确认', failed: '失败', cancelled: '已取消', interrupted: '已中断',
}

export const traceName = name => Object.hasOwn(traceNames, name) ? traceNames[name] : '其他处理步骤'
export const traceType = type => Object.hasOwn(traceTypes, type) ? traceTypes[type] : '其他类型'
export const runStatus = status => Object.hasOwn(runStatuses, status) ? runStatuses[status] : '未知状态'

const toneGroups = [
  ['success', ['succeeded', 'success', 'available', 'enabled', 'active', 'granted', 'allowed', 'completed']],
  ['danger', ['failed', 'error', 'denied', 'disabled', 'unavailable', 'rejected']],
  ['warning', ['partial', 'warning', 'pending', 'preparing_approval', 'awaiting_approval', 'resume_pending', 'waiting_external']],
  ['info', ['queued', 'running', 'processing', 'interrupted', 'cancelled']],
]
export function statusTone(value) {
  for (const [tone, values] of toneGroups) if (values.includes(value)) return tone
  return 'info'
}

export const runPageSize = 10
export const runSequence = (total, page, index) => `第 ${total - ((page - 1) * runPageSize + index)} 次`
export const formatTokens = value => Number.isSafeInteger(value) && value >= 0 ? value.toLocaleString('zh-CN') : '暂不可用'

export function runCost(row, formatCost) {
  if (['queued', 'running', 'preparing_approval', 'awaiting_approval', 'resume_pending', 'waiting_external'].includes(row.status)) return '统计中'
  return row.cost_available ? formatCost(row.total_cost_usd) : '暂不可用'
}

export async function loadRunPage(fetchRuns, page) {
  const result = await fetchRuns({ page, page_size: runPageSize })
  const last = Math.max(1, Math.ceil(result.total / runPageSize))
  return page > last ? loadRunPage(fetchRuns, last) : result
}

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
  const parts = new Intl.DateTimeFormat('zh-CN', {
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


export function filterToolsByRisk(tools, risk) {
  if (risk === 'write') return tools.filter(tool => tool.risk_level === 'write')
  if (risk === 'read') return tools.filter(tool => tool.risk_level !== 'write')
  return tools
}

export async function loadToolCatalog(fetchTools) {
  const data = await fetchTools()
  if (!Array.isArray(data)) throw new Error('Invalid tool response')
  return data
}
