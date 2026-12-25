/**
 * Pure presentation helpers for the admin tool management page.
 * Everything here only reshapes data already returned by admin-only APIs;
 * it never reads credentials or raw database payloads.
 */

export const roleLabels = { admin: '管理员', user: '普通用户' }
export const scopeLabels = {
  own: '本人', cluster: '集群只读', platform: '平台镜像', knowledge: '知识库',
  platform_controller: '平台控制器', platform_pod: '平台 Pod',
}
export const dependencyLabels = {
  checkpoint: '检查点（审批与运行恢复）',
  image_build: '镜像构建服务',
  knowledge: '知识库与报告服务',
}
export const stateScopeLabels = { process: '当前后端进程' }
export const sourceLabels = { ui: '网页发起', agent: 'Agent 发起' }
export const resourceTypeLabels = {
  instance: '实例', controller: '平台控制器', pod: '平台 Pod', image_build: '镜像构建',
}
export const actionLabels = {
  image_build: '构建镜像', create: '创建', start: '启动', stop: '停止', restart: '重启', delete: '删除',
  recreate: '重建实例', update: '修改配置', patch: '修改配置',
  controller_image: '更新容器镜像', controller_resources: '调整容器资源', deployment_scale: '调整副本数',
  cronjob_schedule: '修改调度时间', cronjob_suspend: '暂停或恢复调度', platform_pod_delete: '删除异常平台 Pod',
}
const approvalTones = {
  approved: 'success', not_required: 'info', pending: 'warning', rejected: 'danger', expired: 'info',
}
const executionTones = {
  succeeded: 'success', success: 'success', completed: 'success',
  failed: 'danger', blocked: 'danger', timed_out: 'danger', denied: 'danger', rejected: 'danger',
  unknown: 'warning', manual_attention: 'warning', accepted: 'info', executing: 'warning',
  pending: 'warning', updating: 'warning', started: 'info', cancelled: 'info',
}
export const approvalTone = status => approvalTones[status] || 'info'
export const executionTone = status => executionTones[status] || 'info'
export const requestTone = status => ({ accepted: 'success', rejected: 'danger', unknown: 'warning' }[status] || 'info')

const typeLabels = {
  string: '字符串', integer: '整数', number: '数字', boolean: '布尔值',
  array: '数组', object: '对象', null: '空值',
}

export function safeJson(value) {
  if (value === undefined) return ''
  try {
    return JSON.stringify(value, null, 2) ?? ''
  } catch {
    return ''
  }
}

function compact(value) {
  try {
    return JSON.stringify(value) ?? String(value)
  } catch {
    return String(value)
  }
}

/** Resolve a JSON schema type, including arrays, unions and local $refs. */
export function schemaTypeLabel(prop, root, depth = 0) {
  if (!prop || typeof prop !== 'object' || Array.isArray(prop) || depth > 4) return '未知'
  if (typeof prop.type === 'string') {
    if (prop.type === 'array') {
      const item = prop.items ? schemaTypeLabel(prop.items, root, depth + 1) : null
      return item && item !== '未知' ? `数组<${item}>` : '数组'
    }
    if (prop.type === 'object') return prop.properties || prop.additionalProperties ? '对象' : '对象 / 字典'
    return typeLabels[prop.type] || prop.type
  }
  if (Array.isArray(prop.type)) {
    const names = [...new Set(prop.type.filter(item => typeof item === 'string' && item !== 'null').map(item => typeLabels[item] || item))]
    return names.length ? names.join(' / ') : '未知'
  }
  for (const key of ['anyOf', 'oneOf', 'allOf']) {
    if (Array.isArray(prop[key])) {
      const names = [...new Set(prop[key].map(item => schemaTypeLabel(item, root, depth + 1)).filter(name => name !== '未知'))]
      const concrete = names.filter(name => name !== '空值')
      if (concrete.length) return concrete.join(' / ')
      if (names.length) return names.join(' / ')
    }
  }
  if (typeof prop.$ref === 'string') {
    const name = prop.$ref.split('/').pop()
    const target = root?.$defs?.[name] || root?.definitions?.[name]
    return target ? schemaTypeLabel(target, root, depth + 1) : `引用 ${name}`
  }
  if (Array.isArray(prop.enum) && prop.enum.length) return '枚举'
  if (Object.hasOwn(prop, 'const')) return '常量'
  return '未知'
}

/** Convert a JSON schema input_schema into readable parameter rows. */
export function toolParameterRows(schema) {
  if (!schema || typeof schema !== 'object' || Array.isArray(schema)) return { state: 'unavailable', rows: [] }
  const raw = schema.properties
  if (!raw || typeof raw !== 'object' || Array.isArray(raw)) {
    return Object.keys(schema).length ? { state: 'unavailable', rows: [] } : { state: 'empty', rows: [] }
  }
  const names = Object.keys(raw)
  if (!names.length) return { state: 'empty', rows: [] }
  const required = new Set(Array.isArray(schema.required) ? schema.required.filter(item => typeof item === 'string') : [])
  const rows = names.map(name => {
    const prop = raw[name] && typeof raw[name] === 'object' && !Array.isArray(raw[name]) ? raw[name] : {}
    const enums = Array.isArray(prop.enum) && prop.enum.length
      ? prop.enum.map(item => typeof item === 'string' ? item : compact(item)).join(' / ') : ''
    const limits = []
    if (typeof prop.minimum === 'number') limits.push(`最小 ${prop.minimum}`)
    if (typeof prop.maximum === 'number') limits.push(`最大 ${prop.maximum}`)
    if (typeof prop.minLength === 'number') limits.push(`最短 ${prop.minLength}`)
    if (typeof prop.maxLength === 'number') limits.push(`最长 ${prop.maxLength}`)
    if (typeof prop.pattern === 'string' && prop.pattern) limits.push(`格式 ${prop.pattern}`)
    if (typeof prop.minItems === 'number') limits.push(`至少 ${prop.minItems} 项`)
    if (typeof prop.maxItems === 'number') limits.push(`最多 ${prop.maxItems} 项`)
    const types = Array.isArray(prop.type) ? prop.type : [prop.type]
    const complex = Boolean(prop.properties || prop.items || prop.anyOf || prop.oneOf || prop.allOf ||
      prop.$ref || types.includes('object') || types.includes('array'))
    return {
      name,
      type: schemaTypeLabel(prop, schema),
      required: required.has(name),
      description: typeof prop.description === 'string' && prop.description.trim() ? prop.description.trim() : '—',
      constraints: [enums ? `可选值：${enums}` : '', ...limits].filter(Boolean).join('；'),
      defaultValue: prop.default === undefined ? '—'
        : typeof prop.default === 'string' ? prop.default : compact(prop.default),
      complex,
      json: safeJson(prop) || '{}',
    }
  })
  return { state: 'ready', rows }
}

const argumentLabels = {
  instance_id: '实例 ID', user_id: '用户 ID', tail_lines: '日志行数', limit: '返回数量',
  namespace: 'Namespace', kind: '资源类型', name: '名称', uid: 'UID', container: '容器',
  container_name: '容器名称', container_type: '容器类别', pod_name: 'Pod 名称', source: '来源',
  hours: '时间范围（小时）', page: '页码', previous: '上一页游标', operation_id: '操作编号',
  actions: '操作序列', image: '镜像', image_id: '镜像 ID', cpu_millicores: 'CPU（m）',
  memory_mib: '内存（MiB）', storage_gib: '存储（GiB）', ssh_enabled: 'SSH',
  requests_cpu_m: 'CPU 申请（m）', requests_memory_mib: '内存申请（MiB）',
  limits_cpu_m: 'CPU 上限（m）', limits_memory_mib: '内存上限（MiB）',
  replicas: '副本数', schedule: '调度表达式', suspend: '暂停调度', display_name: '显示名称',
  description: '说明', keyword: '关键词', days: '天数', status: '状态',
  authorization_status: '授权状态', tool_name: '工具名称',
}
const actionNameLabels = {
  create: '创建', start: '启动', stop: '停止', restart: '重启', delete: '删除',
  controller_image: '更新容器镜像', controller_resources: '调整容器资源', deployment_scale: '调整副本数',
  cronjob_schedule: '修改调度时间', cronjob_suspend: '暂停或恢复调度', platform_pod_delete: '删除异常平台 Pod',
  image_build: '构建镜像',
}

function formatArgument(key, value) {
  if (typeof value === 'boolean') return value ? '是' : '否'
  if (key === 'actions' && Array.isArray(value)) return value.map(item => actionNameLabels[item] || String(item)).join('、')
  if (Array.isArray(value)) return value.map(item => item && typeof item === 'object' ? compact(item) : String(item)).join('、')
  if (value && typeof value === 'object') return compact(value)
  return String(value)
}

/** Turn sanitized execution arguments into labeled Chinese rows. */
export function argumentEntries(args) {
  if (!args || typeof args !== 'object' || Array.isArray(args)) return []
  return Object.entries(args)
    .filter(([, value]) => value !== null && value !== undefined && value !== '')
    .map(([key, value]) => ({ key, label: argumentLabels[key] || key, value: formatArgument(key, value) }))
}

export function hasComplexArguments(args) {
  return Boolean(args && typeof args === 'object' &&
    Object.values(args).some(value => value !== null && typeof value === 'object'))
}

function parseTime(value) {
  if (!value) return null
  const text = typeof value === 'string' ? value.trim() : value instanceof Date ? value.toISOString() : ''
  if (!text) return null
  const iso = /(?:Z|[+-]\d{2}:?\d{2})$/i.test(text) ? text : `${text}Z`
  const date = new Date(iso)
  return Number.isNaN(date.getTime()) ? null : { date, iso: text }
}

/** Chronological timeline built only from timestamps actually present. */
export function operationTimeline(detail) {
  if (!detail || typeof detail !== 'object') return []
  const entries = []
  const push = (value, label) => {
    const parsed = parseTime(value)
    if (parsed) entries.push({ ms: parsed.date.getTime(), time: parsed.iso, label })
  }
  push(detail.created_at, '发起操作')
  if (detail.decision_at) {
    const label = detail.approval_status === 'rejected' ? '审批拒绝'
      : detail.approval_status === 'expired' ? '审批过期' : '审批通过'
    push(detail.decision_at, label)
  } else if (detail.approved_at) {
    push(detail.approved_at, '审批通过')
  }
  push(detail.intent_committed_at, '提交执行')
  const committed = parseTime(detail.intent_committed_at)?.date.getTime()
  const started = parseTime(detail.started_at)
  if (started && started.date.getTime() !== committed) push(detail.started_at, '开始执行')
  push(detail.platform_status?.checked_at, '最近一次状态核验')
  push(detail.finished_at, '操作结束')
  entries.sort((a, b) => a.ms - b.ms)
  const merged = []
  for (const entry of entries) {
    const last = merged[merged.length - 1]
    if (last && last.ms === entry.ms) {
      if (!last.label.split(' · ').includes(entry.label)) last.label += ` · ${entry.label}`
    } else merged.push({ ...entry })
  }
  const updated = parseTime(detail.updated_at)
  if (updated && !merged.some(entry => entry.ms === updated.date.getTime())) {
    merged.push({ ms: updated.date.getTime(), time: updated.iso, label: '最近更新' })
    merged.sort((a, b) => a.ms - b.ms)
  }
  return merged.map(({ time, label }) => ({ time, label }))
}

const evidenceLabels = {
  generation: '控制器代次', observed_generation: '已观察代次', fields: '期望配置值',
  active: '活跃 Job 数', last_schedule_time: '最近调度时间', desired: '期望副本数',
  actual_replicas: '当前副本数', ready: '就绪副本数', updated: '已更新副本数',
  available: '可用副本数', reason: '失败原因', current_revision: '当前修订版本',
  update_revision: '目标修订版本', pod_count: 'Pod 数量', abnormal: '异常 Pod',
}
const fieldLabels = {
  image: '镜像', cpu: 'CPU', memory: '内存', replicas: '副本数', schedule: '调度表达式',
  suspend: '调度暂停', 'requests.cpu': 'CPU 申请', 'requests.memory': '内存申请',
  'limits.cpu': 'CPU 上限', 'limits.memory': '内存上限',
}

function fieldLabel(key) {
  return fieldLabels[key] || fieldLabels[key.split('.').slice(-2).join('.')] || key
}

function evidenceValue(key, value) {
  if (key === 'abnormal' && Array.isArray(value)) {
    if (!value.length) return '无'
    return value.map(item => item && typeof item === 'object'
      ? `${item.name || '未知 Pod'}${item.reason ? `（${item.reason}）` : ''}` : String(item)).join('、')
  }
  if (key === 'fields' && value && typeof value === 'object' && !Array.isArray(value)) {
    return Object.entries(value)
      .map(([field, raw]) => `${fieldLabel(field)} = ${raw === null || raw === undefined || raw === '' ? '未设置' : raw}`)
      .join('；')
  }
  if (typeof value === 'boolean') return value ? '是' : '否'
  if (value && typeof value === 'object') return compact(value)
  return String(value)
}

/** Split verification evidence into readable rows plus unknown keys for the collapsed block. */
export function evidenceEntries(evidence) {
  if (!evidence || typeof evidence !== 'object' || Array.isArray(evidence)) return { rows: [], unknown: null }
  const rows = []
  const unknown = {}
  for (const [key, value] of Object.entries(evidence)) {
    if (value === null || value === undefined || value === '') continue
    const label = evidenceLabels[key]
    if (!label) { unknown[key] = value; continue }
    rows.push({ key, label, value: evidenceValue(key, value) })
  }
  const keys = Object.keys(unknown)
  return { rows, unknown: keys.length ? unknown : null }
}

/** Which overview card matches the current tool-catalog filters, or null when mixed. */
export function toolsCardKey({ search = '', risk = 'all', role = 'all', scope = 'all', visibility = 'all', availability = 'all' }) {
  if (String(search || '').trim() !== '') return null
  if (role !== 'all' || scope !== 'all' || visibility !== 'all') return null
  if (risk === 'all' && availability === 'all') return 'all'
  if (risk === 'readonly' && availability === 'all') return 'readonly'
  if (risk === 'write' && availability === 'all') return 'write'
  if (availability === 'enabled' && risk === 'all') return 'enabled'
  return null
}

/** The "selected range calls" card is active only on a pristine audit view. */
export function auditCardKey(tab, filters) {
  if (tab !== 'audit' || !filters) return null
  const dirty = ['tool_name', 'operation_id', 'status', 'authorization_status']
    .some(key => String(filters[key] ?? '').trim() !== '') ||
    (filters.user_id !== null && filters.user_id !== undefined && filters.user_id !== '')
  return dirty ? null : 'calls'
}
