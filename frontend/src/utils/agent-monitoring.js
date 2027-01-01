const traceNames = {
  agent_run: '助手执行流程',
  run_start: '任务创建与调度', trace_init: '初始化 Langfuse 链路', trace_save: '保存链路编号',
  tool_registry: '检查权限与可用工具', model_config: '读取个人模型配置',
  http_clients: '校验地址与准备 HTTP 客户端', llm_client: '初始化模型客户端',
  route_decision: '理解用户问题与意图分类', tool_supplement: '补选只读工具', query_coverage: '分页与结果完整性',
  prompt_load: '加载提示词与保存版本', tool_selection: '筛选工具与计算预算',
  history_prepare: '整理历史与摘要', prompt_build: '构建提示词和上下文', bind_tools: '绑定工具与准备消息',
  graph_build: '构建执行图', graph_execution: '执行图调度与运行', graph_finalize: '核验检查点与审批状态',
  save_steps: '保存准备阶段记录', persist_result: '保存回答与运行结果',
  load_context: '整理对话信息',
  model_call: '模型推理', tool_planning: '工具选择与规划', final_answer: '最终回答',
  conversation_summary: '对话摘要', knowledge_planner: '规划知识检索',
  knowledge_evidence_selection: '模型筛选证据', knowledge_answer: '知识库回答',
  schema: '检查检索索引', query_embedding: '查询向量化 · 平台提供', dense_search: '向量召回', bm25_search: 'BM25 召回',
  rank_fusion: '结果融合', reranker: '重排序', evidence_selection: '确认可用证据',
  prepare_operation: '操作预检查', approval_wait: '等待人工审批', approval_resume: '审批后恢复',
  plan_resume: '恢复操作计划', router_fallback: '意图识别降级',
  prompt_router: '意图识别 · 模型请求', router_validation: '意图识别 · 结果校验',
  router_format_retry: '结构化输出不兼容 · 普通模式重试',
  router_rules: '意图识别降级 · 本地规则匹配', router_all: '意图识别降级 · 使用全部可用分类',
  tool_result_budget:'单条工具结果裁剪', summary_fallback:'摘要降级', knowledge_planner_fallback:'检索规划降级',
  evidence_fallback:'证据选择降级', tool_dispatch: '工具调用',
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
export function formatTokens(value) {
  if (!Number.isSafeInteger(value) || value < 0) return '未提供'
  return Math.floor(value / 1000).toLocaleString('en-US') + '.' + String(value % 1000).padStart(3, '0') + ' K'
}

export function coverage(data) {
  if (!data) return '未记录'
  const label = { complete: '完整', partial: '部分统计', unavailable: '未提供', not_applicable: '未调用' }
  if (data.legacy_runs && !data.calls) return '历史汇总'
  return label[data.completeness] || '未记录'
}

export function tokenCoverage(data) {
  if (!data?.calls) return coverage(data)
  return coverage(data) + '（' + data.complete_calls + '/' + data.calls + ' 次完整）'
}

export function parseTimestamp(value) {
  if (!value) return NaN
  return Date.parse(/Z$|[+-]\d\d:\d\d$/.test(value) ? value : value + 'Z')
}
const timestamp = parseTimestamp

// Measure the union of observed intervals. Graph and tool spans include their children.
export function traceTiming(run, steps) {
  const start = timestamp(run?.started_at)
  const total = run?.duration_ms
  if (!Number.isFinite(start) || !Number.isFinite(total) || total < 0 || !steps.length) return null
  const wall = total + (run.approval_wait_ms || 0)
  const end = start + wall
  const spans = []
  for (const step of steps) {
    if (step.status === 'skipped' || step.step_kind === 'approval') continue
    // Audit-only records can include the entire approval wait.
    if (step.step_kind === 'tool' && step.id.startsWith('tool-') && step.operation_id) continue
    const from = Math.max(start, timestamp(step.started_at))
    const to = Math.min(end, timestamp(step.finished_at))
    if (to > from) spans.push({ from, to, id:step.id })
  }
  spans.sort((a,b) => a.from - b.from)
  let cursor = start, covered = 0
  const bars = new Map()
  for (const { from, to, id } of spans) {
    bars.set(id, { left: (from-start)/wall*100 + '%', width: (to-from)/wall*100 + '%' })
    covered += Math.max(0, to - Math.max(cursor, from))
    cursor = Math.max(cursor, to)
  }
  covered = Math.min(total, covered)
  return { covered, uncovered: total - covered, bars }
}

export const rate = (num, den) => den > 0 ? (num * 100 / den).toFixed(1) + '%' : '暂无'
export const seconds = ms => Number.isFinite(ms) && ms >= 0 ? (ms / 1000).toFixed(3) + ' 秒' : '未记录'
export const tokenHint = (value, data) => [
  Number.isSafeInteger(value) && value >= 0 ? value.toLocaleString('en-US') + ' Token' : '未提供',
  data?.calls ? '已获取用量 ' + data.available_calls + '/' + data.calls + ' 次，缺失 ' + data.missing_calls + ' 次' : '',
  data?.legacy_runs ? '历史汇总 ' + data.legacy_available + '/' + data.legacy_runs + ' 次运行' : '',
].filter(Boolean).join(' · ')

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

function meaningful(v) {
  if (Array.isArray(v)) return v.some(meaningful)
  if (v && typeof v === 'object') return Object.values(v).some(meaningful)
  return typeof v === 'string' ? !!v.trim() : typeof v === 'boolean' || Number.isFinite(v)
}

export function hasMeaningfulDetails(s) {
  const { schema_version, stage, search_id, ...retrieval } = s.details || {}
  return [s.result_data,s.budget,s.quality,s.fallback_action,s.routing,s.attempts,s.tool_name,s.operation_id,
    s.error_code,s.remote,retrieval,s.issue].some(meaningful)
}

export function matchingSteps(steps, filter) {
  if (!filter) return steps
  const map = new Map(steps.map(s => [s.id,s])), ids = new Set()
  for (let s of steps) {
    if (s.status !== filter) continue
    while (s && !ids.has(s.id)) {
      ids.add(s.id)
      s = map.get(s.parent_step_id)
    }
  }
  return steps.filter(s => ids.has(s.id))
}

export function wallAxis(run, steps, now) {
  const start = timestamp(run?.started_at)
  const end = run?.finished_at ? timestamp(run.finished_at) : now
  const width = end - start
  const parents = new Set(steps.map(s=>s.parent_step_id))
  const rows = []
  let slowest = null
  for (const s of steps) {
    const spans = [s,...(s.attempts || []).filter(a=>a.id!==s.id)]
    for (const span of spans) {
      const from = timestamp(span.started_at)
      const active = !span.finished_at && span.status==='started' && !run?.finished_at
      const to = active ? now : timestamp(span.finished_at)
      const missing = ![start,end,from,to].every(Number.isFinite)
      const valid = !missing && width>0 && from>=start && to>=from && to<=end && span.status!=='skipped'
      const bar = valid ? { left:100*(from-start)/width+'%',width:100*(to-from)/width+'%' } : null
      const row = { step:s,span,bar,active,elapsed:valid?to-from:null,
        reason:missing || span.status==='skipped' ? '未采集' : '时间异常' }
      rows.push(row)
      if (valid && !active && s.step_kind!=='approval' && (span!==s || (!parents.has(s.id) && spans.length===1))
        && (!slowest || row.elapsed>slowest.elapsed)) slowest=row
    }
  }
  return {rows,slowest,width:Number.isFinite(width)&&width>0?width:null}
}

function formatAxisOffset(ms) {
  if (ms < 1000) return `${Number(ms.toFixed(1))} 毫秒`
  return `${Number((ms / 1000).toFixed(3))} 秒`
}

// Round the wall clock up to readable, evenly spaced ticks for the timeline table.
export function niceTimeAxis(ms) {
  if (!Number.isFinite(ms) || ms <= 0) return null
  const magnitude = 10 ** Math.floor(Math.log10(ms / 4))
  const step = [1, 2, 2.5, 5, 10].map(n => n * magnitude).find(s => ms / s <= 6) ?? 10 * magnitude
  const width = Math.ceil(ms / step) * step
  const ticks = []
  for (let i = 0; i * step <= width + 1; i++) ticks.push({ offset: i * step, label: formatAxisOffset(i * step) })
  return { width, step, ticks }
}

export function timelineChart(run, wall, observed) {
  const scale = niceTimeAxis(wall?.width)
  if (!scale || !wall?.rows?.length) return null
  const start = parseTimestamp(run?.started_at)
  const rows = wall.rows.map(r => {
    const from = parseTimestamp(r.span.started_at)
    const endValue = r.active ? new Date(observed).toISOString() : r.span.finished_at
    const offset = Number.isFinite(from) && Number.isFinite(start) ? Math.max(0, from - start) : null
    const elapsed = Number.isFinite(r.elapsed) ? r.elapsed : null
    const visible = offset != null && elapsed != null && offset + elapsed <= scale.width + 1
    const left = visible ? offset / scale.width * 100 : null
    const width = visible ? Math.min(elapsed / scale.width * 100, Math.max(0, 100 - left)) : null
    const skipped = r.span.status === 'skipped'
    return {
      ...r,
      startOffset: visible ? offset : null,
      elapsed,
      left,
      width,
      barStyle: visible ? { left: left + '%', width: width + '%' } : null,
      short: visible && width < 8,
      reason: skipped ? '已跳过' : r.reason,
      tone: r.span.status === 'started' ? 'primary' : statusTone(r.span.status),
      startText: formatRunTime(r.span.started_at),
      endText: formatRunTime(endValue),
    }
  })
  return { ...scale, total: wall.width, rows }
}

export function budgetText(b) {
  const scopes = { single_tool:'单条工具结果份额',turn_tools:'本轮 AI 消息与非知识工具结果累计',schema:'工具定义',input:'整体请求',
    evidence:'知识证据',system:'系统提示',user:'用户输入' }
  const reasons = {compressed:'已精简本轮只读工具详情',projection:'已省略非必要字段',placeholder:'详情超限，仅保留执行状态',log_tail:'仅保留日志尾部，前文已省略',trimmed:'已安全裁剪列表',unsafe_trim:'没有可安全裁剪的列表',required_fields:'必要字段已超限'}
  const numbers = [['actual_tokens','实际'],['limit_tokens','有效上限'],['excess_tokens','超出'],['batch_limit','整批上限'],
    ['before_tokens','裁剪前'],['after_tokens','裁剪后'],['minimum_tokens','最小必要结果'],['input_limit','输入总上限'],['safety_margin','安全余量']]
  return ['内部 Token 估算',b.encoding,scopes[b.scope] || b.category,b.trigger_location,b.tool,b.tool_call_id,
    ...numbers.filter(([key],i)=>i<3 || b[key]!=null).map(([key,label])=>label+' '+(b[key]??'未采集')),
    b.compressed_count != null && '精简 '+b.compressed_count+' 条',
    b.returned != null && '共 '+(b.total??'未知')+' 项，保留 '+b.returned+' 项',
    reasons[b.reason] || '请求未通过校验'].filter(Boolean).join(' · ')
}
