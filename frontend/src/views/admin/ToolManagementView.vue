<script setup>
import { computed, onMounted, reactive, ref } from 'vue'
import { useRoute } from 'vue-router'
import { ElMessage } from 'element-plus'
import { agentTools, agentExecutions, agentToolStatistics, adminOperationAudits, adminOperationAudit } from '../../api/agent'
import { actionLabel, statusLabel, attemptLabel } from '../../utils/platformOperation'
import { formatRunTime, loadToolCatalog } from '../../utils/agent-monitoring'
import { copyText } from '../../utils/clipboard'
import {
  approvalTone, argumentEntries, auditCardKey, dependencyLabels, evidenceEntries, executionTone,
  hasComplexArguments, operationTimeline, requestTone, resourceTypeLabels, roleLabels, safeJson,
  scopeLabels, sourceLabels, stateScopeLabels, toolParameterRows, toolsCardKey,
} from '../../utils/toolManagement'
import PlatformOperation from '../../components/PlatformOperation.vue'

const route = useRoute()
const tab = ref(['operations','audit'].includes(route.query.tab) ? route.query.tab : 'tools')
const tools = ref([]), executions = ref([]), operations = ref([]), statistics = ref(null), catalogStats = ref(null)
const busy = ref(false), auditLoading = ref(false), operationsLoading = ref(false), statsState = ref('idle')
const auditRange = ref(null)
const days = ref(7)
const errors = reactive({ catalog: '', stats: '', audit: '', operations: '' })
const error = computed(() => Object.values(errors).filter(Boolean).join(' '))
const base = { page: 1, page_size: 10, user_id: null, status: '', operation_id: '' }
const filters = reactive({ ...base, tool_name: '', authorization_status: '' })
const operationFilters = reactive({ ...base, action: '', namespace: '', resource_type: '', source: '', approval_status: '', resource_name: '', days: null })
const totals = reactive({ executions: 0, operations: 0 })
const search = ref(''), risk = ref('all'), role = ref('all'), scope = ref('all'), visibility = ref('all'), availability = ref('all')
const toolPage = ref(1), pageSize = 10
const ranges = [[1,'近 24 小时'],[7,'近 7 天'],[30,'近 30 天'],[90,'近 90 天'],[0,'全部保留记录']]
const buckets = { calls:'调用', denied:'授权拒绝', succeeded:'成功', failed:'失败/超时', pending:'等待/执行', cancelled:'取消/拒绝/到期', other:'其他' }
const bucketTones = { calls:'indigo', denied:'rose', succeeded:'green', failed:'rose', pending:'amber', cancelled:'slate', other:'slate' }
const period = computed(() => days.value ? { scope: 'period', days: days.value } : { scope: 'all' })
const periodLabel = computed(() => ranges.find(([value]) => value === days.value)?.[1] || '全部保留记录')
const statByName = computed(() => Object.fromEntries((catalogStats.value?.items || []).map(item => [item.tool_name, item])))
const filtered = computed(() => tools.value.filter(t => (risk.value === 'all' || t.risk_level === risk.value) &&
  (role.value === 'all' || t.allowed_roles.includes(role.value)) && (scope.value === 'all' || t.resource_scope === scope.value) &&
  (visibility.value === 'all' || t.internal === (visibility.value === 'internal')) &&
  (availability.value === 'all' || t.enabled === (availability.value === 'enabled')) &&
  `${t.name} ${t.description}`.toLowerCase().includes(search.value.toLowerCase())))
const visible = computed(() => filtered.value.slice((toolPage.value - 1) * pageSize, toolPage.value * pageSize))
const cards = computed(() => [
  { key: 'all', label: '全部工具', hint: '全部已注册工具', tone: 'indigo', value: tools.value.length },
  { key: 'readonly', label: '只读工具', hint: '仅查询，不修改资源', tone: 'teal', value: tools.value.filter(t => t.risk_level === 'readonly').length },
  { key: 'write', label: '写工具', hint: '写操作需审批确认', tone: 'amber', value: tools.value.filter(t => t.risk_level === 'write').length },
  { key: 'enabled', label: '当前可用', hint: '当前后端进程已启用', tone: 'green', value: tools.value.filter(t => t.enabled).length },
  { key: 'calls', label: '所选范围调用', hint: '当前时间范围内的调用', tone: 'blue', value: catalogStats.value?.totals?.calls },
])
const activeCard = computed(() => tab.value === 'tools'
  ? toolsCardKey({ search: search.value, risk: risk.value, role: role.value, scope: scope.value, visibility: visibility.value, availability: availability.value })
  : auditCardKey(tab.value, filters))

function cardValue(card) {
  if (card.key === 'calls') return busy.value || statsState.value !== 'ready' || card.value == null ? '—' : card.value
  return busy.value || errors.catalog ? '—' : card.value ?? '—'
}
function selectCard(key) {
  if (key === 'calls') {
    Object.assign(filters, base, { tool_name: '', authorization_status: '' })
    tab.value = 'audit'
    filteredAudit()
    return
  }
  search.value = ''; risk.value = 'all'; role.value = 'all'; scope.value = 'all'
  visibility.value = 'all'; availability.value = 'all'; toolPage.value = 1
  if (key === 'readonly' || key === 'write') risk.value = key
  if (key === 'enabled') availability.value = 'enabled'
  tab.value = 'tools'
}

let auditRequest = 0, operationRequest = 0, catalogRequest = 0
async function filteredAudit() {
  const request = ++auditRequest
  const params = { ...period.value, ...auditRange.value, ...filters }
  errors.audit = ''
  statistics.value = null
  executions.value = []
  auditLoading.value = true
  try {
    const [rows, summary] = await Promise.all([agentExecutions(params), agentToolStatistics(params)])
    if (request !== auditRequest) return
    executions.value = rows.items
    totals.executions = rows.total
    statistics.value = summary
  } catch { if (request === auditRequest) errors.audit = '工具审计加载失败。' }
  finally { if (request === auditRequest) auditLoading.value = false }
}
async function filteredOperations() {
  const request = ++operationRequest
  errors.operations = ''
  operations.value = []
  operationsLoading.value = true
  try {
    const rows = await adminOperationAudits({ ...operationFilters })
    if (request !== operationRequest) return
    operations.value = rows.items
    totals.operations = rows.total
  } catch { if (request === operationRequest) errors.operations = '业务操作审计加载失败。' }
  finally { if (request === operationRequest) operationsLoading.value = false }
}
async function refresh() {
  const request = ++catalogRequest
  busy.value = true
  errors.catalog = ''
  statsState.value = 'loading'
  catalogStats.value = null
  const results = await Promise.allSettled([loadToolCatalog(agentTools), agentToolStatistics(period.value), filteredAudit(), filteredOperations()])
  if (request !== catalogRequest) return
  if (results[0].status === 'fulfilled') tools.value = results[0].value
  else errors.catalog = '工具目录加载失败。'
  if (results[1].status === 'fulfilled') { catalogStats.value = results[1].value; errors.stats = ''; statsState.value = 'ready' }
  else { errors.stats = '调用统计暂不可用。'; statsState.value = 'failed' }
  busy.value = false
}

async function copyValue(value) {
  if (!value) return
  try { await copyText(String(value)); ElMessage.success('已复制') }
  catch { ElMessage.error('复制失败，请手动选择并复制') }
}

/* ---------- Drawer state ---------- */
const drawerOpen = ref(false), drawerMode = ref('tool')
const toolDetail = ref(null), operationDetail = ref(null), operationSeed = ref(null)
const operationLoading = ref(false), operationError = ref('')
let operationRead = 0
const expandedParam = ref('')

function showTool(tool) {
  toolDetail.value = { ...tool }
  operationDetail.value = null; operationSeed.value = null; operationError.value = ''
  expandedParam.value = ''
  drawerMode.value = 'tool'
  drawerOpen.value = true
}
async function showOperation(operationId, seed = null) {
  const token = ++operationRead
  if (seed) operationSeed.value = seed
  operationDetail.value = null
  operationError.value = ''
  operationLoading.value = true
  drawerMode.value = 'operation'
  drawerOpen.value = true
  try {
    const data = await adminOperationAudit(operationId)
    if (token !== operationRead) return
    operationDetail.value = data
  } catch {
    if (token === operationRead) operationError.value = '操作详情加载失败，请重试。'
  } finally { if (token === operationRead) operationLoading.value = false }
}
function refreshOperation() {
  const id = operationDetail.value?.operation_id || operationSeed.value?.operation_id
  if (id) showOperation(id)
}
function closeDrawer() {
  operationRead++
  operationLoading.value = false
  operationError.value = ''
  toolDetail.value = null; operationDetail.value = null; operationSeed.value = null
}
function inspectCalls(name = '', operation_id = '') {
  Object.assign(filters, base, { tool_name: name, operation_id, authorization_status: '' })
  drawerOpen.value = false
  tab.value = 'audit'
  if (operation_id) { days.value = 0; refresh() }
  else filteredAudit()
}
function inspectOperation(id) {
  tab.value = 'operations'
  Object.assign(operationFilters, base, { operation_id: id, days: null, action: '', namespace: '', source: '', resource_name: '', resource_type: '', approval_status: '' })
  filteredOperations()
  showOperation(id)
}

/* ---------- Tool detail helpers ---------- */
const dependencyText = computed(() => {
  const tool = toolDetail.value
  if (!tool || !Array.isArray(tool.dependencies)) return '未提供依赖信息'
  if (!tool.dependencies.length) return '无额外依赖'
  return tool.dependencies.map(item => dependencyLabels[item] || item).join('、')
})
const toolParams = computed(() => toolParameterRows(toolDetail.value?.input_schema))
const toolSchemaJson = computed(() => safeJson(toolDetail.value?.input_schema) || '参数信息暂不可用')
const toolStats = computed(() => {
  const tool = toolDetail.value
  if (!tool) return { state: 'unavailable' }
  if (statsState.value === 'failed') return { state: 'failed' }
  if (statsState.value !== 'ready' || !catalogStats.value) return { state: 'loading' }
  const item = statByName.value[tool.name]
  return {
    state: 'ready', calls: item?.calls ?? 0, succeeded: item?.succeeded ?? 0, failed: item?.failed ?? 0,
    pending: item?.pending ?? 0, denied: item?.denied ?? 0, cancelled: item?.cancelled ?? 0,
    last: item?.last_called_at || null,
  }
})
function toggleParam(name) { expandedParam.value = expandedParam.value === name ? '' : name }

/* ---------- Operation detail helpers ---------- */
const operationTitle = computed(() => {
  const source = operationDetail.value || operationSeed.value
  return source ? (actionLabel[source.action_type] || source.action_type || '业务操作') : '业务操作详情'
})
const operationSubtitle = computed(() => {
  const source = operationDetail.value || operationSeed.value
  if (!source) return operationLoading.value ? '加载中…' : '—'
  return [resourceTypeLabels[source.resource_type] || source.resource_type, source.namespace, source.resource_name].filter(Boolean).join(' / ') || '—'
})
const operationStatus = computed(() => {
  const status = operationDetail.value?.platform_status
  return status && typeof status === 'object' ? status : null
})
const operationTargetKind = computed(() => {
  const op = operationDetail.value
  if (!op) return '—'
  return op.target_kind || op.platform_preview?.kind || resourceTypeLabels[op.resource_type] || op.resource_type || '—'
})
const operationTarget = computed(() => {
  const op = operationDetail.value
  if (!op) return '—'
  return [operationTargetKind.value, op.namespace, op.resource_name].filter(Boolean).join(' / ') || '—'
})
const operationEvidence = computed(() => evidenceEntries(operationStatus.value?.evidence))
const operationTimelineRows = computed(() => operationTimeline(operationDetail.value || {}))
const platformExtras = computed(() => {
  const op = operationDetail.value
  const preview = op?.platform_preview
  if (!preview) return []
  const rows = []
  if (preview.container_name) rows.push({ label: preview.container_type === 'init' ? '初始化容器' : '容器', value: preview.container_name })
  if (preview.controller) rows.push({ label: '归属控制器', value: `${preview.controller.kind || ''}/${preview.controller.name || ''}` })
  if (preview.reason) rows.push({ label: '异常原因', value: preview.reason })
  if (preview.time_zone) rows.push({ label: '调度时区', value: preview.time_zone })
  if (op.action_type === 'platform_pod_delete' && preview.uid) rows.push({ label: 'Pod UID', value: preview.uid })
  return rows
})
const buildPreviewRows = computed(() => {
  const op = operationDetail.value
  const build = op?.preview?.build
  if (!build || typeof build !== 'object') return []
  const rows = []
  const push = (label, value) => { if (value !== undefined && value !== null && value !== '') rows.push({ label, value: String(value) }) }
  push('构建名称', build.display_name || op.resource_name)
  push('目标镜像', build.target_image_ref)
  push('基础镜像', [build.base, build.base_ref].filter(Boolean).join(' · ') || undefined)
  push('构建器', build.builder)
  push('构建任务编号', build.task_id)
  push('已有镜像摘要', build.existing_digest)
  return rows
})
const isInstanceAction = computed(() => ['create', 'start', 'stop', 'restart', 'delete', 'recreate'].includes(operationDetail.value?.action_type))
const instancePreviewRows = computed(() => {
  const op = operationDetail.value
  if (!op || !isInstanceAction.value) return []
  const preview = op.preview && typeof op.preview === 'object' ? op.preview : {}
  const image = preview.image && typeof preview.image === 'object' ? preview.image : null
  const rows = [
    { label: '实例 ID', value: preview.instance_id ?? '未记录' },
    { label: '实例名称', value: preview.name || op.resource_name || '未记录' },
  ]
  if (preview.image_id != null || image) {
    const name = image?.display_name || image?.image_id || preview.image_id
    const ref = image?.image_ref || preview.image_ref
    rows.push({ label: '镜像', value: [name, ref].filter(Boolean).join(' · ') || '未记录' })
    if (image && typeof image.ssh_supported === 'boolean') rows.push({ label: '支持 SSH', value: image.ssh_supported ? '是' : '否' })
  }
  const hasSpec = ['cpu_millicores', 'memory_mib', 'storage_gib', 'ssh_enabled'].some(key => preview[key] !== undefined && preview[key] !== null)
  if (hasSpec) {
    rows.push({ label: 'CPU', value: preview.cpu_millicores != null ? `${preview.cpu_millicores}m` : '未记录' })
    rows.push({ label: '内存', value: preview.memory_mib != null ? `${preview.memory_mib} MiB` : '未记录' })
    rows.push({ label: '存储', value: preview.storage_gib != null ? `${preview.storage_gib} GiB` : '未记录' })
    if (typeof preview.ssh_enabled === 'boolean' && !(image && typeof image.ssh_supported === 'boolean')) {
      rows.push({ label: 'SSH', value: preview.ssh_enabled ? '是' : '否' })
    }
  }
  return rows
})
const hasChangedFields = computed(() => Array.isArray(operationDetail.value?.changed_fields))
const changeSectionHint = computed(() => {
  const op = operationDetail.value
  if (!op) return ''
  if (op.platform_preview) return '提交前预览的字段变更与风险提示。'
  if (buildPreviewRows.value.length) return '提交时记录的镜像构建摘要。'
  if (isInstanceAction.value) return op.action_type === 'create' ? '创建时记录的实例参数。' : '发起操作时记录的实例信息。'
  if (hasChangedFields.value) return '网页端控制器配置修改。'
  return '历史记录中保存的变更信息。'
})
const operationNeedsChangeSection = computed(() => Boolean(
  operationDetail.value && (operationDetail.value.platform_preview || operationDetail.value.action_type === 'image_build' ||
    isInstanceAction.value || hasChangedFields.value)
))

onMounted(() => {
  if (route.query.time_basis === 'run') {
    const { until, run_id, tool_call_id, user_id } = route.query
    days.value = ranges.some(([n]) => n === Number(route.query.days)) ? Number(route.query.days) : 7
    filters.user_id = Number(user_id) || null
    auditRange.value = { time_basis: 'run', until, run_id, tool_call_id }
  }
  const id = route.query.operation_id
  if (id) { operationFilters.operation_id = id; tab.value = 'operations'; showOperation(id) }
  refresh()
})
</script>

<template>
  <main>
    <div class="page-heading">
      <div>
        <h1>工具管理</h1>
        <p>查看当前后端进程的工具状态、调用统计与审计记录。统计仅涵盖仍保留的 Agent 调用记录。</p>
      </div>
      <div class="page-actions">
        <el-select v-model="days" style="width:160px" aria-label="统计时间范围" @change="auditRange = null; filters.page = 1; refresh()">
          <el-option v-for="[value,label] in ranges" :key="value" :value="value" :label="label"/>
        </el-select>
        <el-button :loading="busy" @click="refresh">刷新</el-button>
      </div>
    </div>

    <el-alert v-if="error" :title="error" type="error" :closable="false" class="notice">
      <el-button link @click="refresh">重试</el-button>
    </el-alert>

    <div class="stats overview-cards" role="group" aria-label="工具总览，点击卡片可联动下方筛选">
      <button
        v-for="card in cards" :key="card.key" type="button"
        class="stat-card overview-card" :class="[`tone-${card.tone}`, { active: activeCard === card.key }]"
        :aria-pressed="activeCard === card.key ? 'true' : 'false'"
        :aria-label="`${card.label}：${cardValue(card)}，${card.hint}`"
        @click="selectCard(card.key)"
      >
        <span class="card-label">{{ card.label }}</span>
        <strong :class="{ pending: busy || (card.key === 'calls' && statsState === 'loading') }">{{ cardValue(card) }}</strong>
        <small>{{ card.hint }}</small>
        <span v-if="activeCard === card.key" class="card-selected">已选</span>
        <i class="card-arrow" aria-hidden="true">→</i>
      </button>
    </div>

    <el-tabs v-model="tab" class="tools-tabs">
      <el-tab-pane label="工具目录" name="tools">
        <section class="table-surface" v-loading="busy">
          <div class="table-heading">
            <div>
              <h2>工具目录</h2>
              <p>实际调用还需满足账号权限及个人模型配置。内部工具只由审批工作流调度。</p>
            </div>
            <span class="count-pill">共 {{ filtered.length }} 条</span>
          </div>
          <div class="filters">
            <el-input v-model="search" placeholder="搜索工具名或说明" clearable @input="toolPage=1"/>
            <el-select v-model="risk" aria-label="工具类型" @change="toolPage=1">
              <el-option label="全部类型" value="all"/><el-option label="只读" value="readonly"/><el-option label="写操作" value="write"/>
            </el-select>
            <el-select v-model="role" aria-label="允许角色" @change="toolPage=1">
              <el-option label="全部角色" value="all"/><el-option label="管理员" value="admin"/><el-option label="普通用户" value="user"/>
            </el-select>
            <el-select v-model="scope" aria-label="资源范围" @change="toolPage=1">
              <el-option label="全部范围" value="all"/>
              <el-option v-for="s in [...new Set(tools.map(t => t.resource_scope))]" :key="s" :label="scopeLabels[s] || s" :value="s"/>
            </el-select>
            <el-select v-model="visibility" aria-label="可见方式" @change="toolPage=1">
              <el-option label="全部可见方式" value="all"/><el-option label="内部工具" value="internal"/><el-option label="Agent 可调用" value="public"/>
            </el-select>
            <el-select v-model="availability" aria-label="可用状态" @change="toolPage=1">
              <el-option label="全部状态" value="all"/><el-option label="当前可用" value="enabled"/><el-option label="不可用" value="disabled"/>
            </el-select>
          </div>
          <el-table v-loading="busy" :data="visible" :empty-text="errors.catalog || '暂无匹配工具'">
            <el-table-column label="工具名称与说明" min-width="280">
              <template #default="{row}">
                <code class="tool-name">{{ row.name }}</code>
                <div class="tool-desc">{{ row.description || '未提供工具说明' }}</div>
              </template>
            </el-table-column>
            <el-table-column label="类型与审批" width="135">
              <template #default="{row}">
                <el-tag :type="row.risk_level === 'write' ? 'warning' : 'success'" effect="light" round size="small">{{ row.risk_level === 'write' ? '写操作' : '只读' }}</el-tag>
                <small>{{ row.requires_approval ? '需确认' : '免审批' }}</small>
              </template>
            </el-table-column>
            <el-table-column label="可见方式" width="120">
              <template #default="{row}">{{ row.internal ? '内部工具' : 'Agent 可调用' }}</template>
            </el-table-column>
            <el-table-column label="角色 / 范围" min-width="160">
              <template #default="{row}">
                {{ row.allowed_roles.map(r => roleLabels[r] || r).join('、') }}
                <small>{{ scopeLabels[row.resource_scope] || row.resource_scope }}</small>
              </template>
            </el-table-column>
            <el-table-column label="状态" min-width="140">
              <template #default="{row}">
                <el-tag :type="row.enabled ? 'success' : 'warning'" effect="light" round size="small">{{ row.enabled ? '当前可用' : '不可用' }}</el-tag>
                <small :class="{ 'warn-text': !row.enabled }">{{ row.reason || '—' }}</small>
              </template>
            </el-table-column>
            <el-table-column label="调用次数" width="100">
              <template #default="{row}">
                <el-button link type="primary" @click="inspectCalls(row.name)">{{ catalogStats ? statByName[row.name]?.calls ?? 0 : '—' }}</el-button>
              </template>
            </el-table-column>
            <el-table-column label="最近调用" min-width="165">
              <template #default="{row}">{{ !catalogStats ? '—' : statByName[row.name] ? formatRunTime(statByName[row.name].last_called_at) : '所选范围无记录' }}</template>
            </el-table-column>
            <el-table-column width="90" fixed="right" label="操作">
              <template #default="{row}">
                <div class="table-actions"><el-button link type="primary" @click="showTool(row)">详情</el-button></div>
              </template>
            </el-table-column>
          </el-table>
          <div class="pager"><el-pagination v-model:current-page="toolPage" :page-size="pageSize" :total="filtered.length" layout="total, prev, pager, next"/></div>
        </section>
      </el-tab-pane>

      <el-tab-pane label="工具审计" name="audit">
        <el-alert v-if="auditRange" type="info" :closable="false">
          按运行创建时间筛选，截止 {{ formatRunTime(auditRange.until) }}
          <span v-if="auditRange.run_id"> · 运行 {{ auditRange.run_id }}</span>
          <span v-if="auditRange.tool_call_id"> · 调用 {{ auditRange.tool_call_id }}</span>
          <el-button link type="primary" @click="auditRange = null; filters.page = 1; filteredAudit()">清除运行筛选</el-button>
        </el-alert>
        <section class="table-surface" v-loading="busy || auditLoading">
          <div class="table-heading">
            <div>
              <h2>工具审计</h2>
              <p>每次调用尝试计一次。计划生成、请求受理和业务完成分别记录，授权拒绝是独立的权限统计。</p>
            </div>
            <span class="count-pill">{{ periodLabel }}</span>
          </div>
          <div class="filters">
            <el-input v-model="filters.tool_name" placeholder="工具名称" clearable/>
            <el-input-number v-model="filters.user_id" :min="1" placeholder="用户 ID"/>
            <el-input v-model="filters.operation_id" placeholder="操作编号" clearable/>
            <el-input v-model="filters.status" placeholder="执行状态" clearable/>
            <el-select v-model="filters.authorization_status" clearable placeholder="授权状态">
              <el-option label="允许" value="allowed"/><el-option label="拒绝" value="denied"/>
            </el-select>
            <el-button @click="filters.page=1; filteredAudit()">筛选</el-button>
          </div>

          <div v-if="statistics" class="audit-summary" aria-label="调用汇总">
            <span v-for="(label,key) in buckets" :key="key" class="summary-pill" :class="`tone-${bucketTones[key]}`">
              <em>{{ label }}</em><strong>{{ statistics.totals[key] ?? 0 }}</strong>
            </span>
          </div>
          <div v-else-if="errors.audit" class="empty-card">调用统计暂不可用</div>
          <div v-else class="empty-card">调用统计加载中…</div>

          <template v-if="statistics">
            <h3 class="subsection-title">按工具汇总</h3>
            <div class="detail-table">
              <el-table :data="statistics.items" max-height="320" empty-text="所选范围内暂无调用">
                <el-table-column prop="tool_name" label="按工具汇总" min-width="230"/>
                <el-table-column v-for="(label,key) in buckets" :key="key" :prop="key" :label="label" min-width="105"/>
                <el-table-column label="最近调用" min-width="165">
                  <template #default="{row}">{{ formatRunTime(row.last_called_at) }}</template>
                </el-table-column>
              </el-table>
            </div>
          </template>

          <h3 class="subsection-title">调用明细</h3>
          <div class="detail-table">
            <el-table :data="executions" :empty-text="errors.audit || '暂无调用'">
              <el-table-column type="expand">
                <template #default="{row}">
                  <div class="exec-detail">
                    <div class="exec-block">
                      <strong>调用参数</strong>
                      <div v-if="argumentEntries(row.arguments).length" class="kv-grid">
                        <div v-for="entry in argumentEntries(row.arguments)" :key="entry.key">
                          <em>{{ entry.label }}</em><span>{{ entry.value }}</span>
                        </div>
                      </div>
                      <p v-else class="muted">未记录调用参数</p>
                      <details v-if="hasComplexArguments(row.arguments)" class="tech-details">
                        <summary>技术信息</summary>
                        <pre class="code-block">{{ safeJson(row.arguments) }}</pre>
                      </details>
                    </div>
                    <div class="exec-block">
                      <strong>执行结果</strong>
                      <div class="kv-grid">
                        <div><em>授权状态</em><span>{{ statusLabel(row.authorization_status) }}</span></div>
                        <div><em>执行状态</em><span>{{ attemptLabel(row) }}</span></div>
                        <div><em>耗时</em><span>{{ row.duration_ms == null ? '—' : `${row.duration_ms} ms` }}</span></div>
                        <div><em>错误码</em><span>{{ row.error_code || '—' }}</span></div>
                        <div class="wide"><em>结果摘要</em><span>{{ row.result_summary || '—' }}</span></div>
                      </div>
                    </div>
                  </div>
                </template>
              </el-table-column>
              <el-table-column label="时间" min-width="165"><template #default="{row}">{{ formatRunTime(row.created_at) }}</template></el-table-column>
              <el-table-column prop="tool_name" label="工具" min-width="210"/>
              <el-table-column label="类型"><template #default="{row}">{{ row.risk_level === 'write' ? '写操作' : '只读' }}</template></el-table-column>
              <el-table-column label="用户" min-width="115"><template #default="{row}">{{ row.username || '—' }} #{{ row.user_id }}</template></el-table-column>
              <el-table-column label="授权"><template #default="{row}"><el-tag :type="row.authorization_status === 'allowed' ? 'success' : row.authorization_status === 'denied' ? 'danger' : 'info'" effect="light" round size="small">{{ statusLabel(row.authorization_status) }}</el-tag></template></el-table-column>
              <el-table-column label="执行" min-width="140"><template #default="{row}"><el-tag :type="executionTone(row.execution_status)" effect="light" round size="small">{{ attemptLabel(row) }}</el-tag></template></el-table-column>
              <el-table-column label="耗时 ms"><template #default="{row}">{{ row.duration_ms ?? '—' }}</template></el-table-column>
              <el-table-column label="运行编号" min-width="155" show-overflow-tooltip>
                <template #default="{row}"><router-link v-if="row.run_id" :to="{path:'/admin/agent',query:{run_id:row.run_id}}">{{ row.run_id }}</router-link></template>
              </el-table-column>
              <el-table-column label="操作编号" min-width="165">
                <template #default="{row}"><a v-if="row.operation_id" href="#" @click.prevent="inspectOperation(row.operation_id)">{{ row.operation_id }}</a><span v-else>—</span></template>
              </el-table-column>
              <el-table-column prop="error_code" label="错误码" min-width="130"><template #default="{row}">{{ row.error_code || '—' }}</template></el-table-column>
            </el-table>
          </div>
          <div class="pager">
            <el-pagination v-model:current-page="filters.page" :page-size="filters.page_size" :total="totals.executions" layout="total, prev, pager, next" @current-change="filteredAudit"/>
          </div>
        </section>
      </el-tab-pane>

      <el-tab-pane label="业务操作审计" name="operations">
        <section class="table-surface" v-loading="busy || operationsLoading">
          <div class="table-heading">
            <div>
              <h2>业务操作审计</h2>
              <p>记录网页端与 Agent 发起的实例、控制器、Pod 和镜像构建操作，展示审批、请求与实际状态。</p>
            </div>
            <span class="count-pill">共 {{ totals.operations }} 条</span>
          </div>
          <div class="filters">
            <el-select v-model="operationFilters.source" placeholder="来源" clearable>
              <el-option label="网页" value="ui"/><el-option label="Agent" value="agent"/>
            </el-select>
            <el-input-number v-model="operationFilters.user_id" :min="1" placeholder="用户 ID"/>
            <el-input v-for="(label,key) in {action:'动作',status:'执行状态',approval_status:'审批状态',resource_type:'资源类型',namespace:'命名空间',resource_name:'资源名称',operation_id:'操作编号'}" :key="key" v-model="operationFilters[key]" :placeholder="label" clearable/>
            <el-select v-model="operationFilters.days" clearable placeholder="全部保留记录">
              <el-option v-for="[n,label] in ranges.slice(0,4)" :key="n" :label="label" :value="n"/>
            </el-select>
            <el-button @click="operationFilters.page=1; filteredOperations()">筛选</el-button>
          </div>
          <el-table :data="operations" :empty-text="errors.operations || '暂无操作'">
            <el-table-column label="时间" min-width="165"><template #default="{row}">{{ formatRunTime(row.created_at) }}</template></el-table-column>
            <el-table-column label="操作者" min-width="115"><template #default="{row}">{{ row.actor_name || '—' }}<template v-if="row.actor_user_id"> #{{ row.actor_user_id }}</template></template></el-table-column>
            <el-table-column label="来源"><template #default="{row}">{{ sourceLabels[row.source] || row.source || '—' }}</template></el-table-column>
            <el-table-column label="动作" min-width="150"><template #default="{row}">{{ actionLabel[row.action_type] || row.action_type }}</template></el-table-column>
            <el-table-column label="类型" min-width="115"><template #default="{row}">{{ resourceTypeLabels[row.resource_type] || row.resource_type || '—' }}</template></el-table-column>
            <el-table-column label="资源" min-width="175"><template #default="{row}">{{ row.namespace ? `${row.namespace}/` : '' }}{{ row.resource_name || '—' }}</template></el-table-column>
            <el-table-column label="目标用户" min-width="115"><template #default="{row}">{{ row.target_name || (row.target_user_id ? `#${row.target_user_id}` : '—') }}</template></el-table-column>
            <el-table-column label="审批" min-width="110"><template #default="{row}"><el-tag :type="approvalTone(row.approval_status)" effect="light" round size="small">{{ statusLabel(row.approval_status) }}</el-tag></template></el-table-column>
            <el-table-column label="执行" min-width="110"><template #default="{row}"><el-tag :type="executionTone(row.execution_status)" effect="light" round size="small">{{ statusLabel(row.execution_status) }}</el-tag></template></el-table-column>
            <el-table-column prop="result_summary" label="结果" show-overflow-tooltip min-width="170"><template #default="{row}">{{ row.result_summary || '—' }}</template></el-table-column>
            <el-table-column fixed="right" width="90" label="操作">
              <template #default="{row}">
                <div class="table-actions"><el-button link type="primary" @click="showOperation(row.operation_id, row)">详情</el-button></div>
              </template>
            </el-table-column>
          </el-table>
          <div class="pager">
            <el-pagination v-model:current-page="operationFilters.page" :page-size="operationFilters.page_size" :total="totals.operations" layout="total, prev, pager, next" @current-change="filteredOperations"/>
          </div>
        </section>
      </el-tab-pane>
    </el-tabs>

    <el-drawer
      v-model="drawerOpen" :size="drawerMode === 'tool' ? 'min(780px, 96vw)' : 'min(840px, 96vw)'"
      append-to-body destroy-on-close @closed="closeDrawer"
    >
      <template #header>
        <div class="drawer-heading">
          <template v-if="drawerMode === 'tool' && toolDetail">
            <span class="drawer-eyebrow">TOOL DETAIL</span>
            <strong>{{ toolDetail.name }}</strong>
            <span class="drawer-sub">{{ toolDetail.description || '未提供工具说明' }}</span>
          </template>
          <template v-else>
            <span class="drawer-eyebrow">OPERATION AUDIT</span>
            <strong>{{ operationTitle }}</strong>
            <span class="drawer-sub">{{ operationSubtitle }}</span>
          </template>
        </div>
      </template>

      <!-- ================= Tool detail ================= -->
      <div v-if="drawerMode === 'tool' && toolDetail" class="detail-body">
        <section class="detail-hero">
          <div class="hero-top">
            <el-tag :type="toolDetail.risk_level === 'write' ? 'warning' : 'success'" effect="dark" round>{{ toolDetail.risk_level === 'write' ? '写操作工具' : '只读工具' }}</el-tag>
            <el-tag :type="toolDetail.enabled ? 'success' : 'danger'" effect="light" round>{{ toolDetail.enabled ? '当前可用' : '不可用' }}</el-tag>
            <el-tag v-for="item in toolDetail.allowed_roles || []" :key="item" type="info" effect="plain" round>{{ roleLabels[item] || item }}</el-tag>
            <el-tag effect="plain" round>{{ toolDetail.internal ? '内部工具' : 'Agent 可调用' }}</el-tag>
            <el-tag :type="toolDetail.requires_approval ? 'warning' : 'success'" effect="plain" round>{{ toolDetail.requires_approval ? '需人工确认' : '免审批' }}</el-tag>
          </div>
          <h3>{{ toolDetail.name }}</h3>
          <p class="hero-desc">{{ toolDetail.description || '未提供工具说明' }}</p>
          <p v-if="toolDetail.internal" class="hero-note">内部工具由平台审批或执行流程调用，不直接提供给 Agent 模型选择。</p>
          <div class="hero-foot">
            <span class="mono">资源范围 {{ scopeLabels[toolDetail.resource_scope] || toolDetail.resource_scope || '未知' }}</span>
            <span>状态范围 {{ stateScopeLabels[toolDetail.state_scope] || toolDetail.state_scope || '未提供' }}</span>
          </div>
        </section>

        <section class="detail-section">
          <div class="section-head"><div><h3>基本信息</h3></div></div>
          <div class="facts-card">
            <dl class="fact-grid">
              <div class="wide">
                <dt>工具名称</dt>
                <dd class="mono-value">{{ toolDetail.name }}
                  <el-button link type="primary" @click="copyValue(toolDetail.name)">复制</el-button>
                </dd>
              </div>
              <div><dt>工具类型</dt><dd>{{ toolDetail.risk_level === 'write' ? '写操作工具' : '只读工具' }}</dd></div>
              <div><dt>允许角色</dt><dd>{{ (toolDetail.allowed_roles || []).map(item => roleLabels[item] || item).join('、') || '—' }}</dd></div>
              <div><dt>资源范围</dt><dd>{{ scopeLabels[toolDetail.resource_scope] || toolDetail.resource_scope || '—' }}</dd></div>
              <div><dt>调用方式</dt><dd>{{ toolDetail.internal ? '内部工具' : 'Agent 可调用' }}</dd></div>
              <div><dt>是否需要审批</dt><dd>{{ toolDetail.requires_approval ? '需要人工确认' : '不需要' }}</dd></div>
            </dl>
          </div>
        </section>

        <section class="detail-section">
          <div class="section-head"><div><h3>运行状态</h3></div></div>
          <div class="facts-card">
            <dl class="fact-grid">
              <div><dt>当前状态</dt><dd><el-tag :type="toolDetail.enabled ? 'success' : 'danger'" effect="light" round size="small">{{ toolDetail.enabled ? '当前可用' : '不可用' }}</el-tag></dd></div>
              <div><dt>状态范围</dt><dd>{{ stateScopeLabels[toolDetail.state_scope] || toolDetail.state_scope || '未提供' }}</dd></div>
              <div><dt>依赖状态</dt><dd>{{ dependencyText }}</dd></div>
              <div><dt>不可用原因</dt><dd :class="{ 'warn-text': !toolDetail.enabled && toolDetail.reason }">{{ toolDetail.enabled ? '—' : (toolDetail.reason || '未提供原因') }}</dd></div>
            </dl>
          </div>
          <p class="section-note">“当前可用”仅表示当前后端进程中的工具状态，不代表所有后端 Pod，也不代表每个用户都具有调用权限。</p>
        </section>

        <section class="detail-section">
          <div class="section-head">
            <div>
              <h3>调用统计</h3>
              <p class="hint">统计范围：{{ periodLabel }} · 调用次数为工具调用尝试次数。</p>
            </div>
          </div>
          <div class="stats-card">
            <template v-if="toolStats.state === 'ready'">
              <div class="stat-tiles">
                <div class="stat-tile tone-indigo"><em>调用次数</em><strong>{{ toolStats.calls }}</strong></div>
                <div class="stat-tile tone-green"><em>成功</em><strong>{{ toolStats.succeeded }}</strong></div>
                <div class="stat-tile tone-rose"><em>失败 / 超时</em><strong>{{ toolStats.failed }}</strong></div>
                <div class="stat-tile tone-amber"><em>等待 / 执行中</em><strong>{{ toolStats.pending }}</strong></div>
              </div>
              <p class="stat-recent">最近调用：{{ toolStats.last ? formatRunTime(toolStats.last) : '所选范围内无调用记录' }}</p>
              <p class="stat-sub">授权拒绝 {{ toolStats.denied }} 次 · 取消 / 拒绝 / 到期 {{ toolStats.cancelled }} 次</p>
            </template>
            <div v-else-if="toolStats.state === 'loading'" class="stats-state">统计加载中…</div>
            <div v-else class="stats-state warn-text">统计暂不可用</div>
            <div class="stats-actions">
              <el-button type="primary" @click="inspectCalls(toolDetail.name)">查看该工具调用记录</el-button>
            </div>
          </div>
        </section>

        <section class="detail-section">
          <div class="section-head">
            <div>
              <h3>输入参数</h3>
              <p v-if="toolParams.state === 'ready'" class="hint">共 {{ toolParams.rows.length }} 个参数；复杂类型可展开查看结构。</p>
              <p v-else class="hint">根据工具声明的参数 schema 生成。</p>
            </div>
          </div>
          <div v-if="toolParams.state === 'empty'" class="empty-card">该工具无需输入参数。</div>
          <div v-else-if="toolParams.state === 'unavailable'" class="empty-card">参数信息暂不可用</div>
          <div v-else class="param-table" role="table" aria-label="输入参数">
            <div class="param-row param-head" role="row">
              <span>参数</span><span>类型</span><span>必填</span><span>说明</span><span>默认值</span>
            </div>
            <template v-for="param in toolParams.rows" :key="param.name">
              <div class="param-row" role="row">
                <code class="param-name">{{ param.name }}</code>
                <span class="param-type">{{ param.type }}</span>
                <span><el-tag :type="param.required ? 'warning' : 'info'" effect="plain" round size="small">{{ param.required ? '是' : '否' }}</el-tag></span>
                <div class="param-desc">{{ param.description }}<small v-if="param.constraints">{{ param.constraints }}</small></div>
                <code class="param-default">{{ param.defaultValue }}</code>
              </div>
              <div v-if="param.complex" class="param-more" role="row">
                <el-button link type="primary" @click="toggleParam(param.name)">{{ expandedParam === param.name ? '收起参数结构' : '展开参数结构' }}</el-button>
                <pre v-if="expandedParam === param.name" class="code-block">{{ param.json }}</pre>
              </div>
            </template>
          </div>
          <details class="tech-details">
            <summary>技术信息（参数 schema）</summary>
            <pre class="code-block">{{ toolSchemaJson }}</pre>
          </details>
        </section>
      </div>

      <!-- ================= Operation detail ================= -->
      <div v-else-if="drawerMode === 'operation'" class="detail-body">
        <el-skeleton v-if="operationLoading && !operationDetail" :rows="7" animated />
        <div v-else-if="operationError && !operationDetail" class="error-card">
          <p>{{ operationError }}</p>
          <el-button type="primary" @click="refreshOperation">重试</el-button>
        </div>
        <template v-else-if="operationDetail">
          <section class="detail-hero">
            <div class="hero-top">
              <el-tag effect="plain" round>{{ sourceLabels[operationDetail.source] || operationDetail.source || '来源未知' }}</el-tag>
              <el-tag :type="approvalTone(operationDetail.approval_status)" effect="light" round>{{ statusLabel(operationDetail.approval_status) }}</el-tag>
              <el-tag :type="executionTone(operationDetail.execution_status)" effect="dark" round>{{ statusLabel(operationDetail.execution_status) }}</el-tag>
              <el-tag v-if="operationStatus?.actual" :type="executionTone(operationStatus.actual)" effect="light" round>实际：{{ statusLabel(operationStatus.actual) }}</el-tag>
            </div>
            <h3>{{ actionLabel[operationDetail.action_type] || operationDetail.action_type || '业务操作' }}</h3>
            <p class="hero-desc">{{ operationTarget }}</p>
            <div class="hero-meta">
              <div class="wide">
                <em>操作编号</em>
                <span class="mono">{{ operationDetail.operation_id }}
                  <el-button link type="primary" @click="copyValue(operationDetail.operation_id)">复制</el-button>
                </span>
              </div>
              <div><em>发起人</em><span>{{ operationDetail.actor_name || '未记录' }}<template v-if="operationDetail.actor_user_id"> #{{ operationDetail.actor_user_id }}</template></span></div>
              <div><em>发起方式</em><span>{{ sourceLabels[operationDetail.source] || operationDetail.source || '—' }}</span></div>
              <div><em>操作类型</em><span>{{ actionLabel[operationDetail.action_type] || operationDetail.action_type || '—' }}</span></div>
              <div><em>资源类型</em><span>{{ operationTargetKind }}</span></div>
              <div><em>目标用户</em><span>{{ operationDetail.target_name || (operationDetail.target_user_id ? `#${operationDetail.target_user_id}` : '—') }}</span></div>
              <div><em>发起时间</em><span>{{ formatRunTime(operationDetail.created_at) }}</span></div>
              <div><em>结束时间</em><span>{{ operationDetail.finished_at ? formatRunTime(operationDetail.finished_at) : '尚未结束' }}</span></div>
            </div>
            <div v-if="operationDetail.error_code || operationDetail.actor_role || (operationDetail.expires_at && !operationDetail.finished_at)" class="hero-foot">
              <span v-if="operationDetail.error_code" class="hero-warn">错误码 {{ operationDetail.error_code }}</span>
              <span v-if="operationDetail.actor_role">操作者身份 {{ roleLabels[operationDetail.actor_role] || operationDetail.actor_role }}</span>
              <span v-if="operationDetail.expires_at && !operationDetail.finished_at">审批有效期至 {{ formatRunTime(operationDetail.expires_at) }}</span>
            </div>
          </section>

          <section v-if="operationNeedsChangeSection" class="detail-section">
            <div class="section-head"><div><h3>变更内容</h3><p class="hint">{{ changeSectionHint }}</p></div></div>
            <template v-if="operationDetail.platform_preview">
              <PlatformOperation :operation="operationDetail" :show-status="false" :show-target="false" />
              <div v-if="platformExtras.length" class="facts-card">
                <dl class="fact-grid">
                  <div v-for="row in platformExtras" :key="row.label"><dt>{{ row.label }}</dt><dd :class="{ 'mono-value': row.label === 'Pod UID' }">{{ row.value }}</dd></div>
                </dl>
              </div>
              <p v-if="operationDetail.action_type === 'platform_pod_delete'" class="section-note">该操作删除的是异常 Pod，不是控制器；控制器可能重建 Pod，孤立 Pod 不保证重建。</p>
            </template>
            <template v-else-if="buildPreviewRows.length">
              <div class="facts-card">
                <dl class="fact-grid">
                  <div v-for="row in buildPreviewRows" :key="row.label" :class="{ wide: row.label === '目标镜像' }">
                    <dt>{{ row.label }}</dt><dd class="mono-value">{{ row.value }}</dd>
                  </div>
                </dl>
              </div>
            </template>
            <template v-else-if="instancePreviewRows.length">
              <div class="facts-card">
                <dl class="fact-grid">
                  <div v-for="row in instancePreviewRows" :key="row.label"><dt>{{ row.label }}</dt><dd>{{ row.value }}</dd></div>
                </dl>
              </div>
              <p v-if="operationDetail.action_type !== 'create'" class="section-note">历史记录仅保留发起操作时的目标标识，未保存当时的资源规格。</p>
            </template>
            <div v-else-if="hasChangedFields" class="facts-card">
              <template v-if="operationDetail.changed_fields.length">
                <div class="changed-head"><span class="changed-count">修改了 {{ operationDetail.changed_fields.length }} 个字段</span></div>
                <div class="chip-list">
                  <el-tag v-for="field in operationDetail.changed_fields" :key="field" effect="plain" round size="small" class="mono-chip">{{ field }}</el-tag>
                </div>
                <p class="section-note">网页端历史记录只保存字段路径，修改前后的值未保存，无法回显。</p>
              </template>
              <p v-else class="muted">未记录具体变更字段。</p>
            </div>
            <div v-else class="empty-card">该操作未记录可展示的变更内容。</div>
          </section>

          <section class="detail-section">
            <div class="section-head"><div><h3>审批与执行</h3><p class="hint">审批、Kubernetes 请求与实际生效状态分别记录。</p></div></div>
            <div class="facts-card">
              <dl class="fact-grid">
                <div><dt>审批状态</dt><dd><el-tag :type="approvalTone(operationDetail.approval_status)" effect="light" round size="small">{{ statusLabel(operationDetail.approval_status) }}</el-tag></dd></div>
                <div><dt>执行状态</dt><dd><el-tag :type="executionTone(operationDetail.execution_status)" effect="light" round size="small">{{ statusLabel(operationDetail.execution_status) }}</el-tag></dd></div>
                <template v-if="operationStatus">
                  <div><dt>请求状态</dt><dd><el-tag :type="requestTone(operationStatus.request)" effect="light" round size="small">{{ statusLabel(operationStatus.request) }}</el-tag></dd></div>
                  <div><dt>实际状态</dt><dd><el-tag :type="executionTone(operationStatus.actual)" effect="light" round size="small">{{ statusLabel(operationStatus.actual) }}</el-tag></dd></div>
                  <div><dt>最近核验</dt><dd>{{ operationStatus.checked_at ? formatRunTime(operationStatus.checked_at) : '尚未核验' }}</dd></div>
                  <div v-if="operationStatus.expected_generation != null"><dt>期望代次</dt><dd>{{ operationStatus.expected_generation }}</dd></div>
                </template>
                <div class="wide"><dt>操作结果</dt><dd>{{ operationDetail.result_summary || '—' }}</dd></div>
                <div v-if="operationDetail.error_code"><dt>错误码</dt><dd class="mono-value">{{ operationDetail.error_code }}</dd></div>
                <div v-if="operationDetail.expires_at"><dt>审批有效期至</dt><dd>{{ formatRunTime(operationDetail.expires_at) }}</dd></div>
              </dl>
            </div>
            <div v-if="operationEvidence.rows.length" class="facts-card">
              <div class="card-title">核验信息</div>
              <dl class="fact-grid">
                <div v-for="row in operationEvidence.rows" :key="row.key" :class="{ wide: row.key === 'fields' }">
                  <dt>{{ row.label }}</dt><dd>{{ row.value }}</dd>
                </div>
              </dl>
            </div>
            <details v-if="operationEvidence.unknown" class="tech-details">
              <summary>核验技术信息</summary>
              <pre class="code-block">{{ safeJson(operationEvidence.unknown) }}</pre>
            </details>
          </section>

          <section v-if="operationTimelineRows.length" class="detail-section">
            <div class="section-head"><div><h3>操作时间线</h3><p class="hint">仅展示记录中实际存在的时间节点。</p></div></div>
            <ol class="timeline">
              <li v-for="entry in operationTimelineRows" :key="`${entry.time}-${entry.label}`">
                <i aria-hidden="true"></i>
                <time class="mono">{{ formatRunTime(entry.time) }}</time>
                <span>{{ entry.label }}</span>
              </li>
            </ol>
          </section>

          <section class="detail-section">
            <div class="section-head"><div><h3>关联信息</h3><p class="hint">关联的工具调用与 Agent 运行。</p></div></div>
            <div class="facts-card">
              <dl class="fact-grid">
                <div class="wide">
                  <dt>关联工具</dt>
                  <dd>
                    <div v-if="operationDetail.calls?.length" class="chip-list">
                      <el-tag v-for="call in operationDetail.calls" :key="call.id ?? call.tool_name" :type="executionTone(call.execution_status)" effect="light" round size="small" class="mono-chip">{{ call.tool_name }} · {{ statusLabel(call.execution_status) }}</el-tag>
                    </div>
                    <span v-else class="muted">不适用</span>
                  </dd>
                </div>
                <div class="wide">
                  <dt>关联运行</dt>
                  <dd>
                    <router-link v-if="operationDetail.run_id" :to="{ path: '/admin/agent', query: { run_id: operationDetail.run_id } }" class="mono-link">{{ operationDetail.run_id }}</router-link>
                    <span v-else class="muted">不适用</span>
                  </dd>
                </div>
                <div v-if="operationDetail.plan_item_id" class="wide"><dt>计划项编号</dt><dd class="mono-value">{{ operationDetail.plan_item_id }}</dd></div>
              </dl>
              <div class="related-actions">
                <el-button v-if="operationDetail.calls?.length" type="primary" @click="inspectCalls('', operationDetail.operation_id)">查看关联工具调用</el-button>
                <el-button :loading="operationLoading" @click="refreshOperation">刷新详情</el-button>
                <el-button @click="copyValue(operationDetail.operation_id)">复制操作编号</el-button>
              </div>
            </div>
          </section>
        </template>
      </div>
    </el-drawer>
  </main>
</template>

<style scoped>
/* ---------- Overview cards ---------- */
.overview-cards { display: grid; grid-template-columns: repeat(auto-fit, minmax(170px, 1fr)); gap: var(--panel-gap); margin: 18px 0 6px; }
.overview-cards > * { min-width: 0; }
.overview-card {
  position: relative;
  display: block;
  width: 100%;
  text-align: left;
  font: inherit;
  appearance: none;
  color: inherit;
  cursor: pointer;
  border: 1px solid var(--border);
  border-radius: var(--panel-radius);
  background: var(--surface);
  box-shadow: var(--panel-shadow);
  transition: transform .16s ease, box-shadow .16s ease, border-color .16s ease;
  --card-a: var(--primary);
  --card-b: #8a7dff;
}
.overview-card.tone-teal { --card-a: #00b8a9; --card-b: #56d3c7; }
.overview-card.tone-amber { --card-a: #dd8a1c; --card-b: #f0b45a; }
.overview-card.tone-green { --card-a: #0f9d76; --card-b: #4cc79c; }
.overview-card.tone-blue { --card-a: #2563eb; --card-b: #60a5fa; }
.overview-card::after { background: linear-gradient(90deg, var(--card-a), var(--card-b)); opacity: .95; }
.overview-card:hover { transform: translateY(-2px); box-shadow: var(--panel-shadow-hover); border-color: var(--border-strong); }
.overview-card:focus-visible { outline: 2px solid var(--card-a); outline-offset: 2px; }
.overview-card.active {
  border-color: var(--card-a);
  box-shadow: inset 0 0 0 1px var(--card-a), var(--panel-shadow-hover);
}
.overview-card.active .card-label { color: var(--card-a); }
.overview-card strong { margin: 14px 0 6px; }
.overview-card strong.pending { opacity: .45; }
.overview-card small { color: var(--text-secondary); font-size: 11.5px; line-height: 1.5; }
.card-label { font-weight: 600; letter-spacing: .01em; }
.card-selected {
  position: absolute; top: 14px; right: 14px;
  display: inline-flex; align-items: center; padding: 2px 8px; border-radius: 999px;
  font-family: var(--font-mono); font-size: 10px; font-weight: 700; letter-spacing: .06em;
  color: #fff; background: var(--card-a);
}
.card-arrow {
  position: absolute; right: 16px; bottom: 14px;
  font-size: 13px; color: var(--text-disabled); transition: transform .16s ease, color .16s ease;
}
.overview-card:hover .card-arrow, .overview-card.active .card-arrow { color: var(--card-a); transform: translateX(2px); }

/* ---------- Tabs / shared surface bits ---------- */
.tools-tabs :deep(.el-tabs__header) { margin-bottom: 16px; }
.tools-tabs :deep(.el-tabs__item) { padding: 0 18px; height: 40px; }
.count-pill {
  display: inline-flex; align-items: center; padding: 4px 12px; border-radius: 999px;
  border: 1px solid var(--border); background: var(--surface-muted);
  font-family: var(--font-mono); font-size: 11.5px; color: var(--text-secondary);
}
.filters {
  display: flex; flex-wrap: wrap; align-items: center; gap: 10px;
  margin: 0 20px 16px; padding: 12px;
  border: 1px solid var(--border); border-radius: 14px; background: var(--surface-muted);
}
.filters .el-input, .filters .el-select, .filters .el-input-number { width: 160px; }
.filters .el-button { margin-left: auto; }
.pager { padding: 14px 20px; overflow: auto; border-top: 1px solid var(--border); }
.pager :deep(.el-pagination) { flex-wrap: wrap; row-gap: 8px; }
.tool-name { font-family: var(--font-mono); font-size: 12.5px; font-weight: 600; color: var(--text-primary); overflow-wrap: anywhere; }
.tool-desc { margin-top: 4px; color: var(--text-secondary); font-size: 12.5px; line-height: 1.55; overflow-wrap: anywhere; }
small { display: block; margin-top: 4px; color: var(--text-secondary); font-size: 11.5px; line-height: 1.5; overflow-wrap: anywhere; }
.warn-text { color: var(--danger) !important; }
.muted { color: var(--text-secondary); font-size: 12.5px; }
a { color: var(--el-color-primary); overflow-wrap: anywhere; }
code, pre { white-space: pre-wrap; overflow-wrap: anywhere; }

.subsection-title {
  margin: 18px 20px 10px; font-family: var(--font-display); font-size: 15px; font-weight: 700;
  letter-spacing: -.015em; color: var(--text-primary);
}
.detail-table { margin: 0 20px; border: 1px solid var(--border); border-radius: 14px; overflow: hidden; background: var(--surface); }
.detail-table + .detail-table { margin-top: 10px; }

.audit-summary { display: flex; flex-wrap: wrap; gap: 8px; margin: 0 20px 4px; }
.summary-pill {
  display: inline-flex; align-items: center; gap: 8px; padding: 7px 12px;
  border: 1px solid var(--border); border-radius: 12px; background: var(--surface);
  --pill-tone: var(--text-secondary);
}
.summary-pill em { font-style: normal; font-size: 12px; color: var(--text-secondary); }
.summary-pill strong { font-family: var(--font-display); font-size: 17px; font-weight: 700; letter-spacing: -.03em; color: var(--pill-tone); font-variant-numeric: tabular-nums; }
.summary-pill.tone-indigo { --pill-tone: var(--primary); background: var(--primary-soft); }
.summary-pill.tone-green { --pill-tone: var(--success); background: var(--success-soft); }
.summary-pill.tone-rose { --pill-tone: var(--danger); background: var(--danger-soft); }
.summary-pill.tone-amber { --pill-tone: var(--warning); background: var(--warning-soft); }
.summary-pill.tone-slate { --pill-tone: var(--info); background: var(--info-soft); }

.exec-detail { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 12px; padding: 14px 16px; background: var(--surface-muted); }
.exec-block { min-width: 0; padding: 12px 14px; border: 1px solid var(--border); border-radius: 12px; background: var(--surface); }
.exec-block > strong { display: block; margin-bottom: 10px; font-size: 12px; font-weight: 700; letter-spacing: .02em; color: var(--text-secondary); }
.kv-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(150px, 1fr)); gap: 8px 16px; }
.kv-grid > div { min-width: 0; }
.kv-grid .wide { grid-column: 1 / -1; }
.kv-grid em { display: block; margin-bottom: 2px; font-style: normal; font-family: var(--font-mono); font-size: 10px; letter-spacing: .08em; text-transform: uppercase; color: var(--text-secondary); }
.kv-grid span { font-size: 12.5px; color: var(--text-primary); overflow-wrap: anywhere; }

/* ---------- Detail drawer ---------- */
.drawer-heading { display: flex; flex-direction: column; gap: 4px; min-width: 0; }
.drawer-eyebrow { font-family: var(--font-mono); font-size: 10px; font-weight: 600; letter-spacing: .16em; color: var(--primary); }
.drawer-heading strong { font-family: var(--font-display); font-size: 19px; font-weight: 700; letter-spacing: -.02em; color: var(--text-primary); overflow-wrap: anywhere; }
.drawer-sub { color: var(--text-secondary); font-size: 12px; overflow-wrap: anywhere; }
.detail-body { display: flex; flex-direction: column; gap: 20px; }

.detail-hero {
  position: relative; overflow: hidden; padding: 20px;
  border: 1px solid var(--border); border-radius: 16px;
  background: linear-gradient(135deg, #f6f4ff 0%, #f1fbf8 62%, #ffffff 100%);
  box-shadow: var(--panel-shadow);
}
.detail-hero::before { content: ''; position: absolute; inset: 0 0 auto; height: 3px; background: linear-gradient(90deg, var(--primary), var(--accent)); }
.hero-top { display: flex; align-items: center; flex-wrap: wrap; gap: 8px; }
.detail-hero h3 { margin: 12px 0 8px; font-family: var(--font-display); font-size: 22px; font-weight: 700; letter-spacing: -.02em; color: var(--text-primary); overflow-wrap: anywhere; }
.hero-desc { margin: 0 0 4px; color: var(--text-secondary); font-size: 13px; line-height: 1.65; overflow-wrap: anywhere; }
.hero-note { margin: 8px 0 0; padding: 8px 12px; border-radius: 10px; background: var(--warning-soft); color: #7c4e0b; font-size: 12.5px; line-height: 1.6; }
.hero-meta { display: grid; grid-template-columns: repeat(auto-fit, minmax(160px, 1fr)); gap: 12px 18px; margin-top: 14px; }
.hero-meta > div { min-width: 0; }
.hero-meta .wide { grid-column: 1 / -1; }
.hero-meta em { display: block; font-style: normal; margin-bottom: 3px; font-family: var(--font-mono); font-size: 10.5px; letter-spacing: .1em; text-transform: uppercase; color: var(--text-secondary); }
.hero-meta span { display: block; font-size: 13px; color: var(--text-primary); overflow-wrap: anywhere; }
.hero-meta .mono { font-family: var(--font-mono); font-size: 12px; line-height: 1.55; }
.hero-foot { display: flex; flex-wrap: wrap; gap: 8px 16px; margin-top: 16px; padding-top: 12px; border-top: 1px dashed var(--border-strong); color: var(--text-secondary); font-size: 12px; }
.hero-foot .mono { font-family: var(--font-mono); font-size: 11.5px; overflow-wrap: anywhere; }
.hero-warn { color: var(--danger); font-weight: 600; }

.detail-section { display: flex; flex-direction: column; gap: 12px; }
.section-head { display: flex; align-items: flex-end; justify-content: space-between; flex-wrap: wrap; gap: 12px; }
.section-head h3 { margin: 0; font-family: var(--font-display); font-size: 16px; font-weight: 700; letter-spacing: -.015em; color: var(--text-primary); }
.section-head .hint { margin: 5px 0 0; font-size: 12px; color: var(--text-secondary); }
.section-note { margin: 0; color: var(--text-secondary); font-size: 12px; line-height: 1.6; }

.facts-card, .stats-card {
  padding: 16px; border: 1px solid var(--border); border-radius: 14px;
  background: var(--surface); box-shadow: 0 1px 2px rgb(21 27 53 / 4%);
}
.card-title { margin-bottom: 10px; font-family: var(--font-mono); font-size: 10.5px; font-weight: 600; letter-spacing: .1em; text-transform: uppercase; color: var(--text-secondary); }
.fact-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(160px, 1fr)); gap: 12px 18px; margin: 0; }
.fact-grid > div { min-width: 0; }
.fact-grid .wide { grid-column: 1 / -1; }
.fact-grid dt { margin-bottom: 3px; font-family: var(--font-mono); font-size: 10px; letter-spacing: .08em; text-transform: uppercase; color: var(--text-secondary); }
.fact-grid dd { margin: 0; font-size: 13px; font-weight: 600; color: var(--text-primary); line-height: 1.6; overflow-wrap: anywhere; }
.fact-grid dd.mono-value { font-family: var(--font-mono); font-size: 11.5px; font-weight: 500; }
.fact-grid dd .el-button { margin-left: 4px; }

.stats-card { display: flex; flex-direction: column; gap: 10px; }
.stat-tiles { display: grid; grid-template-columns: repeat(auto-fit, minmax(120px, 1fr)); gap: 10px; }
.stat-tile {
  padding: 12px; border-radius: 12px; border: 1px solid var(--border); background: var(--surface-muted);
  --tile-tone: var(--primary);
}
.stat-tile em { display: block; font-style: normal; font-size: 11.5px; color: var(--text-secondary); }
.stat-tile strong { display: block; margin-top: 4px; font-family: var(--font-display); font-size: 22px; font-weight: 700; letter-spacing: -.03em; color: var(--tile-tone); font-variant-numeric: tabular-nums; }
.stat-tile.tone-indigo { --tile-tone: var(--primary); background: var(--primary-soft); }
.stat-tile.tone-green { --tile-tone: var(--success); background: var(--success-soft); }
.stat-tile.tone-rose { --tile-tone: var(--danger); background: var(--danger-soft); }
.stat-tile.tone-amber { --tile-tone: var(--warning); background: var(--warning-soft); }
.stats-state { padding: 14px; border: 1px dashed var(--border-strong); border-radius: 12px; background: var(--surface-muted); text-align: center; color: var(--text-secondary); font-size: 13px; }
.stat-recent { margin: 0; font-size: 12.5px; color: var(--text-primary); font-variant-numeric: tabular-nums; }
.stat-sub { margin: 0; font-size: 11.5px; color: var(--text-secondary); }
.stats-actions { display: flex; justify-content: flex-end; padding-top: 4px; }

.param-table { border: 1px solid var(--border); border-radius: 14px; overflow: hidden; background: var(--surface); }
.param-row {
  display: grid; grid-template-columns: minmax(110px, 1.1fr) 100px 64px minmax(160px, 2.2fr) minmax(70px, .8fr);
  align-items: start; gap: 10px; padding: 12px 16px; border-bottom: 1px solid var(--border);
}
.param-row:last-child { border-bottom: none; }
.param-head {
  background: linear-gradient(to bottom, #f8f9fe, #f4f5fc);
  font-family: var(--font-mono); font-size: 10px; font-weight: 700; letter-spacing: .08em; text-transform: uppercase;
  color: var(--text-secondary);
}
.param-name { font-family: var(--font-mono); font-size: 12.5px; font-weight: 700; color: var(--primary); align-self: center; }
.param-type { font-size: 12px; color: var(--text-primary); align-self: center; }
.param-desc { font-size: 12.5px; line-height: 1.6; color: var(--text-primary); overflow-wrap: anywhere; }
.param-desc small { margin-top: 4px; color: var(--text-secondary); font-family: var(--font-mono); font-size: 11px; }
.param-default { font-family: var(--font-mono); font-size: 11.5px; color: var(--text-secondary); align-self: center; overflow-wrap: anywhere; }
.param-more { padding: 0 16px 12px; border-bottom: 1px solid var(--border); background: var(--surface-muted); }
.param-more:last-child { border-bottom: none; }
.param-more .code-block { margin-top: 6px; }

.tech-details { margin-top: 2px; }
.tech-details summary { cursor: pointer; font-size: 12px; color: var(--text-secondary); padding: 4px 0; }
.tech-details summary:focus-visible { outline: 2px solid var(--primary); outline-offset: 2px; border-radius: 4px; }
.code-block {
  margin: 8px 0 0; padding: 14px; max-height: 260px; overflow: auto;
  border-radius: 12px; background: #101828; color: #dbe6f5;
  font-family: var(--font-mono); font-size: 11.5px; line-height: 1.65;
}
.empty-card {
  padding: 24px; border: 1px dashed var(--border-strong); border-radius: 14px;
  background: var(--surface-muted); color: var(--text-secondary); font-size: 13px; text-align: center;
}
.error-card {
  display: flex; flex-direction: column; align-items: center; gap: 12px; padding: 28px;
  border: 1px solid var(--border); border-radius: 16px; background: var(--surface); text-align: center;
}
.error-card p { margin: 0; color: var(--danger); font-size: 13px; }

.changed-head { margin-bottom: 10px; }
.changed-count {
  display: inline-flex; align-items: center; padding: 3px 10px; border-radius: 999px;
  font-family: var(--font-mono); font-size: 11px; font-weight: 700; color: var(--primary); background: var(--primary-soft);
}
.chip-list { display: flex; flex-wrap: wrap; gap: 6px; }
.mono-chip { font-family: var(--font-mono); font-size: 11.5px; max-width: 100%; }
.mono-link { font-family: var(--font-mono); font-size: 12px; word-break: break-all; }

.related-actions { display: flex; flex-wrap: wrap; gap: 8px; margin-top: 14px; padding-top: 14px; border-top: 1px dashed var(--border-strong); }
.related-actions .el-button + .el-button { margin-left: 0; }

/* ---------- Timeline ---------- */
.timeline { list-style: none; margin: 0; padding: 4px 0 0 4px; display: flex; flex-direction: column; }
.timeline li { position: relative; display: flex; flex-wrap: wrap; align-items: baseline; gap: 10px; padding: 0 0 16px 22px; }
.timeline li:last-child { padding-bottom: 0; }
.timeline li::before { content: ''; position: absolute; left: 4px; top: 7px; bottom: -6px; width: 1px; background: var(--border-strong); }
.timeline li:last-child::before { display: none; }
.timeline li i { position: absolute; left: 0; top: 4px; width: 9px; height: 9px; border-radius: 50%; background: var(--surface); border: 2px solid var(--primary); }
.timeline li:last-child i { background: var(--primary); }
.timeline time { font-family: var(--font-mono); font-size: 11.5px; color: var(--text-secondary); font-variant-numeric: tabular-nums; }
.timeline span { font-size: 13px; font-weight: 600; color: var(--text-primary); }

@media (max-width: 900px) {
  .exec-detail { grid-template-columns: 1fr; }
  .param-row { grid-template-columns: 1fr 1fr; }
  .param-head { display: none; }
  .param-desc { grid-column: 1 / -1; }
  .param-more { padding-top: 4px; }
}
@media (max-width: 767px) {
  .overview-cards { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  .overview-card strong { font-size: 26px; }
  .filters .el-input, .filters .el-select, .filters .el-input-number { width: 100%; flex: 1 1 100%; }
  .filters .el-button { margin-left: 0; width: 100%; }
  .filters, .detail-table, .audit-summary, .subsection-title { margin-left: 14px; margin-right: 14px; }
  .hero-meta, .fact-grid { grid-template-columns: 1fr 1fr; }
  .stat-tiles { grid-template-columns: repeat(2, minmax(0, 1fr)); }
}
</style>
