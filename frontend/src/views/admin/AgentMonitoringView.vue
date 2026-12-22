<script setup>
import { computed, onMounted, reactive, ref } from 'vue'
import { ElMessage } from 'element-plus'
import { agentMetrics, monitoringApi, agentTools, agentExecutions, adminOperationAudits } from '../../api/agent'
import { useUserStore } from '../../stores/user'
import {
  loadToolCatalog, runPageSize, loadRunPage, formatTokens, runCost, formatRunTime,
  formatSeconds, runSequence, runStatus, statusTone, filterToolsByRisk,
  traceCost, traceName, traceType,
} from '../../utils/agent-monitoring'

const admin = useUserStore().hasRole('admin')
const api = monitoringApi(admin)
const runPage = ref(1), runTotal = ref(0), rate = ref(null), runsLoading = ref(false)
let runsRequest = 0, traceRequest = 0
const metrics = ref(null), runs = ref([]), tools = ref([]), executions = ref([]), loading = ref(false)
const runsError = ref(false), metricsError = ref(false), operationError = ref(false), auditError = ref(false)
const toolsLoading = ref(false), toolsError = ref(false)
const auditView = ref('tools')
const traceOpen = ref(false), trace = ref(null), traceRun = ref(null)

const operationAudits = ref([])
const operationFilters = reactive({ page: 1, page_size: runPageSize, user_id: null, action: '', status: '' })
const filters = reactive({ page: 1, page_size: runPageSize, user_id: null, tool_name: '', status: '', days: 7 })
const toolFilters = reactive({ risk: 'all' })
const toolPage = ref(1)
const operationTotal = ref(0), executionTotal = ref(0)

const riskOptions = [
  { value: 'all', label: '全部工具' },
  { value: 'read', label: '只读工具' },
  { value: 'write', label: '写操作工具' },
]
const readToolCount = computed(() => tools.value.filter(item => item.risk_level !== 'write').length)
const writeToolCount = computed(() => tools.value.filter(item => item.risk_level === 'write').length)
const filteredTools = computed(() => filterToolsByRisk(tools.value, toolFilters.risk))
const pagedTools = computed(() => filteredTools.value.slice(
  (toolPage.value - 1) * runPageSize, toolPage.value * runPageSize,
))
function changeToolRisk() { toolPage.value = 1 }
function pageTotal(data) {
  if (Number.isSafeInteger(data?.total)) return data.total
  const size = data?.page_size || runPageSize
  return (data?.items?.length || 0) + ((data?.page || 1) - 1) * size
}

function formatCost(usd) {
  if (usd == null || usd === '' || (rate.value ?? metrics.value?.usd_to_cny_rate) == null) return '暂不可用'
  const amount = Number(usd) * Number(rate.value ?? metrics.value?.usd_to_cny_rate)
  if (!Number.isFinite(amount) || amount < 0) return '暂不可用'
  if (amount > 0 && amount < 0.000001) return '<¥0.000001'
  return `¥${amount.toLocaleString('zh-CN', { minimumFractionDigits: 2, maximumFractionDigits: 6 })}`
}

async function loadOperations() {
  try {
    const data = await adminOperationAudits(operationFilters)
    operationAudits.value = data.items || []
    operationTotal.value = pageTotal(data)
    operationError.value = false
  } catch { operationError.value = true }
}

async function loadAudit() {
  try {
    const data = await agentExecutions(filters)
    executions.value = data.items || []
    executionTotal.value = pageTotal(data)
    auditError.value = false
  } catch { auditError.value = true }
}

async function openTrace(row, cursor = null) {
  const request = ++traceRequest
  try {
    const result = await api.trace(row.id, cursor)
    if (request !== traceRequest) return
    traceRun.value = row
    trace.value = result
    traceOpen.value = true
  } catch { ElMessage.error('暂时无法获取链路详情') }
}

async function loadRuns(page = runPage.value) {
  const request = ++runsRequest
  runsLoading.value = true
  try {
    const result = await loadRunPage(api.runs, page)
    if (request !== runsRequest) return
    runs.value = result.items
    runsError.value = false
    runTotal.value = result.total
    runPage.value = result.page
    rate.value = result.usd_to_cny_rate
  } catch {
    if (request === runsRequest) { runsError.value = true; ElMessage.error('暂时无法获取运行记录') }
  } finally {
    if (request === runsRequest) runsLoading.value = false
  }
}

async function loadTools() {
  toolsLoading.value = true
  toolsError.value = false
  try {
    tools.value = await loadToolCatalog(agentTools)
    toolPage.value = 1
  } catch {
    tools.value = []
    toolsError.value = true
  } finally {
    toolsLoading.value = false
  }
}

async function refresh() {
  loading.value = true
  try {
    const requests = [loadRuns()]
    if (admin) requests.push(
      agentMetrics().then(data => { metrics.value = data; metricsError.value = false }).catch(() => { metricsError.value = true }),
      loadTools(),
      loadAudit(), loadOperations(),
    )
    await Promise.all(requests)
  } catch { ElMessage.error('助手监控数据暂不可用') } finally { loading.value = false }
}

onMounted(refresh)
</script>

<template>
  <main>
    <div class="page-heading">
      <div>
        <h1>助手监控</h1>
        <p>{{ admin ? '查看平台 AI 助手运行情况、Token 消耗和执行链路。' : '查看个人 AI 助手运行记录、Token 消耗和执行链路。' }}</p>
      </div>
      <div class="page-actions"><el-button :loading="loading" @click="refresh">刷新</el-button></div>
    </div>

    <el-alert v-if="admin && metricsError" :title="metrics ? '运行指标刷新失败，展示上次获取的数据' : '运行指标暂不可用'" type="warning" :closable="false" class="notice" />
    <div v-if="admin && metrics" class="stats">
      <div v-for="item in [
        { label: '请求数', value: metrics.runs ?? '暂无' },
        { label: '成功率', value: metrics.runs && metrics.succeeded != null ? `${(metrics.succeeded * 100 / metrics.runs).toFixed(1)}%` : '暂无' },
        { label: '部分完成', value: metrics.partial ?? '暂无' },
        { label: '失败数', value: metrics.failed ?? '暂无' },
        { label: '平均耗时', value: metrics.average_duration_ms == null ? '暂无' : `${Math.round(metrics.average_duration_ms)} ms` },
        { label: 'P95 耗时', value: metrics.p95_duration_ms == null ? '暂无' : `${metrics.p95_duration_ms} ms` },
        { label: '工具调用', value: metrics.tool_calls ?? '暂无' },
        { label: '工具成功率', value: metrics.tool_calls && metrics.tool_succeeded != null ? `${(metrics.tool_succeeded * 100 / metrics.tool_calls).toFixed(1)}%` : '暂无' },
        { label: '鉴权拒绝', value: metrics.tool_denied ?? '暂无' },
        { label: 'Token', value: metrics.tokens ?? '暂无' },
        { label: '成本', value: formatCost(metrics.cost) },
      ]" :key="item.label" class="stat-card">
        <span>{{ item.label }}</span>
        <strong>{{ item.value }}</strong>
      </div>
    </div>
    <p v-if="admin && metrics" class="exchange-note">人民币金额为估算值，配置汇率：1 USD = {{ metrics.usd_to_cny_rate }} CNY</p>
    <el-alert v-if="admin && metrics?.langfuse_status !== 'available'" title="Langfuse 指标暂不可用，Token 和成本未显示为零。" type="info" :closable="false" class="notice" />

    <section class="table-surface section">
      <div class="table-heading"><h2>最近运行</h2></div>
      <el-alert v-if="runsError" :title="runs.length ? '运行记录刷新失败，当前显示上次获取的数据' : '运行记录暂不可用'" type="warning" :closable="false" />
      <el-table v-loading="runsLoading" :data="runs" :empty-text="runsError ? '运行记录暂不可用' : '暂无运行记录'" row-key="id">
        <el-table-column label="运行序号" min-width="112"><template #default="{ $index }">{{ runSequence(runTotal, runPage, $index) }}</template></el-table-column>
        <el-table-column v-if="admin" label="用户名" min-width="110" show-overflow-tooltip><template #default="{ row }">{{ row.username || '—' }}</template></el-table-column>
        <el-table-column label="状态" width="112">
          <template #default="{ row }"><el-tag :type="statusTone(row.status)" size="small" effect="light" round>{{ runStatus(row.status) }}</el-tag></template>
        </el-table-column>
        <el-table-column prop="duration_ms" label="耗时 ms" width="100" align="right" />
        <el-table-column label="总 Token" min-width="108" align="right"><template #default="{ row }">{{ formatTokens(row.total_tokens) }}</template></el-table-column>
        <el-table-column label="成本" min-width="125" align="right"><template #default="{ row }">{{ runCost(row, formatCost) }}</template></el-table-column>
        <el-table-column v-if="admin" prop="error_code" label="错误" min-width="100" show-overflow-tooltip />
        <el-table-column label="时间" min-width="180"><template #default="{ row }">{{ formatRunTime(row.created_at) }}</template></el-table-column>
        <el-table-column label="链路详情" width="112" fixed="right">
          <template #default="{ row }"><div class="table-actions"><el-button link type="primary" @click="openTrace(row)">查看</el-button></div></template>
        </el-table-column>
      </el-table>
      <div class="table-pagination">
        <el-pagination :current-page="runPage" :page-size="runPageSize" :total="runTotal" :disabled="runsLoading"
          layout="total, prev, pager, next, jumper" @update:current-page="loadRuns" />
      </div>
    </section>

    <template v-if="admin">
      <el-tabs v-model="auditView" class="audit-tabs">
        <el-tab-pane label="工具状态" name="tools" />
        <el-tab-pane label="业务操作审计" name="operations" />
        <el-tab-pane label="工具审计" name="audit" />
      </el-tabs>
      <el-alert v-if="auditView === 'operations' && operationError" title="业务审计加载失败，已有数据可能过期" type="warning" :closable="false" />
      <el-alert v-if="auditView === 'audit' && auditError" title="工具审计加载失败，已有数据可能过期" type="warning" :closable="false" />

      <section v-show="auditView === 'tools'" class="table-surface section">
        <div class="table-heading"><h2>工具状态</h2></div>
        <p class="scope-note">状态仅反映处理本次请求的后端进程。检查点状态基于最近一次连接和迁移版本检查。</p>
        <el-alert v-if="toolsError" title="工具目录加载失败，请刷新重试" type="error" :closable="false" />
        <template v-else>
          <div class="filters">
            <el-select v-model="toolFilters.risk" class="risk-select" aria-label="工具风险类型" @change="changeToolRisk">
              <el-option v-for="option in riskOptions" :key="option.value" :value="option.value" :label="option.label" />
            </el-select>
            <span class="filter-summary">只读 {{ readToolCount }} · 写操作 {{ writeToolCount }}</span>
          </div>
          <el-table v-loading="toolsLoading" :data="pagedTools" empty-text="暂无工具">
            <el-table-column prop="name" label="名称" min-width="190" />
            <el-table-column prop="description" label="说明" />
            <el-table-column label="角色"><template #default="{ row }">{{ row.allowed_roles.join(', ') }}</template></el-table-column>
            <el-table-column prop="resource_scope" label="范围" />
            <el-table-column label="风险" width="100">
              <template #default="{ row }">
                <el-tag :type="row.risk_level === 'write' ? 'warning' : 'info'" size="small" effect="light" round>
                  {{ row.risk_level === 'write' ? '写操作' : '只读' }}
                </el-tag>
              </template>
            </el-table-column>
            <el-table-column label="当前状态" width="112">
              <template #default="{ row }">
                <el-tag :type="row.enabled ? 'success' : 'danger'" size="small" effect="light" round>
                  {{ row.enabled ? '可用' : '暂不可用' }}
                </el-tag>
              </template>
            </el-table-column>
            <el-table-column label="不可用原因" min-width="180"><template #default="{ row }">{{ row.reason || '—' }}</template></el-table-column>
          </el-table>
          <div class="table-pagination">
            <el-pagination v-model:current-page="toolPage" :page-size="runPageSize" :total="filteredTools.length"
              layout="total, prev, pager, next" />
          </div>
        </template>
      </section>

      <section v-show="auditView === 'operations'" class="table-surface section">
        <div class="table-heading"><h2>业务操作审计</h2></div>
        <div class="filters">
          <el-input-number v-model="operationFilters.user_id" :min="1" placeholder="用户 ID" />
          <el-input v-model="operationFilters.action" placeholder="操作类型" clearable />
          <el-input v-model="operationFilters.status" placeholder="执行状态" clearable />
          <el-button @click="operationFilters.page = 1; loadOperations()">筛选</el-button>
        </div>
        <el-table :data="operationAudits">
          <el-table-column prop="actor_name" label="用户" />
          <el-table-column prop="action_type" label="操作" />
          <el-table-column prop="resource_name" label="实例" />
          <el-table-column prop="source" label="来源" />
          <el-table-column prop="approval_status" label="审批" />
          <el-table-column label="状态">
            <template #default="{ row }"><el-tag :type="statusTone(row.execution_status)" size="small" effect="light" round>{{ row.execution_status }}</el-tag></template>
          </el-table-column>
          <el-table-column prop="created_at" label="时间" min-width="160" />
        </el-table>
        <div class="table-pagination">
          <el-pagination v-model:current-page="operationFilters.page" :page-size="operationFilters.page_size"
            :total="operationTotal" layout="total, prev, pager, next, jumper" @update:current-page="loadOperations" />
        </div>
      </section>

      <section v-show="auditView === 'audit'" class="table-surface section">
        <div class="table-heading"><h2>工具审计</h2></div>
        <div class="filters">
          <el-input-number v-model="filters.user_id" :min="1" placeholder="用户 ID" />
          <el-input v-model="filters.tool_name" placeholder="工具名称" clearable />
          <el-input v-model="filters.status" placeholder="执行状态" clearable />
          <el-input-number v-model="filters.days" :min="1" :max="90" aria-label="查询天数" />
          <el-button @click="filters.page = 1; loadAudit()">筛选</el-button>
        </div>
        <el-table :data="executions">
          <el-table-column type="expand">
            <template #default="{ row }"><div class="audit-detail">安全参数：{{ JSON.stringify(row.arguments) }}<br>结果摘要：{{ row.result_summary || '暂无' }}</div></template>
          </el-table-column>
          <el-table-column prop="user_id" label="用户 ID" width="90" />
          <el-table-column prop="tool_name" label="工具" min-width="180" />
          <el-table-column label="鉴权">
            <template #default="{ row }"><el-tag :type="statusTone(row.authorization_status)" size="small" effect="light" round>{{ row.authorization_status }}</el-tag></template>
          </el-table-column>
          <el-table-column label="状态">
            <template #default="{ row }"><el-tag :type="statusTone(row.execution_status)" size="small" effect="light" round>{{ row.execution_status }}</el-tag></template>
          </el-table-column>
          <el-table-column prop="duration_ms" label="耗时 ms" />
          <el-table-column prop="error_code" label="错误" />
          <el-table-column prop="created_at" label="时间" min-width="160" />
        </el-table>
        <div class="table-pagination">
          <el-pagination v-model:current-page="filters.page" :page-size="filters.page_size" :total="executionTotal"
            layout="total, prev, pager, next, jumper" @update:current-page="loadAudit" />
        </div>
      </section>
    </template>

    <el-dialog v-model="traceOpen" align-center append-to-body title="链路详情" width="min(900px, 92vw)">
      <el-alert v-if="trace?.status !== 'available'" title="Trace 暂不可用或显示缓存数据" type="info" :closable="false" />
      <div class="trace-summary">
        <span>本次总耗时：{{ formatSeconds(trace?.summary?.duration_seconds) }}</span>
        <span>本次总成本：{{ trace?.summary?.cost_available ? formatCost(trace.summary.total_cost_usd) : '暂不可用' }}</span>
      </div>
      <el-table :data="trace?.items || []">
        <el-table-column label="名称"><template #default="{ row }">{{ traceName(row.name) }}</template></el-table-column>
        <el-table-column label="类型"><template #default="{ row }">{{ traceType(row.type) }}</template></el-table-column>
        <el-table-column label="耗时"><template #default="{ row }">{{ formatSeconds(row.latency) }}</template></el-table-column>
        <el-table-column label="模型"><template #default="{ row }">{{ row.model || '-' }}</template></el-table-column>
        <el-table-column label="成本"><template #default="{ row }">{{ traceCost(row, formatCost) }}</template></el-table-column>
      </el-table>
      <div v-if="trace?.cursor" class="trace-next"><el-button @click="openTrace(traceRun, trace.cursor)">下一页</el-button></div>
    </el-dialog>
  </main>
</template>

<style scoped>
.audit-tabs { margin-top: 24px; }
.stats {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(140px, 1fr));
  gap: var(--panel-gap);
}
.scope-note { color: var(--text-secondary); margin: 0 var(--panel-padding) var(--panel-gap); font-size: 13px; }
.exchange-note { color: var(--text-secondary); font-size: 12px; }
.section, .notice { margin-top: var(--panel-gap); }
.filters, .trace-summary {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 10px;
}
.filters { padding: 0 var(--panel-padding) var(--panel-gap); }
.filters .el-input { flex: 1 1 160px; max-width: 220px; }
.risk-select { width: 160px; }
.filter-summary { color: var(--text-secondary); font-size: 12.5px; font-family: var(--font-mono); }
.audit-detail { padding: 12px var(--panel-padding); line-height: 1.8; overflow-wrap: anywhere; }
.trace-summary { margin: var(--panel-gap) 0; color: var(--text-secondary); }
.trace-next { display: flex; justify-content: flex-end; margin-top: var(--panel-gap); }
</style>
