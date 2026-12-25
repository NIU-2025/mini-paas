<script setup>
import { onMounted, ref } from 'vue'
import { useRoute } from 'vue-router'
import { ElMessage } from 'element-plus'
import { agentMetrics, monitoringApi } from '../../api/agent'
import { useUserStore } from '../../stores/user'
import {
  runPageSize, loadRunPage, formatTokens, runCost, formatRunTime,
  formatSeconds, runSequence, runStatus, statusTone,
  traceCost, traceName, traceType,
} from '../../utils/agent-monitoring'

const admin = useUserStore().hasRole('admin')
const api = monitoringApi(admin)
const runPage = ref(1), runTotal = ref(0), rate = ref(null), runsLoading = ref(false)
let runsRequest = 0, traceRequest = 0
const metrics = ref(null), runs = ref([]), loading = ref(false)
const runsError = ref(false), metricsError = ref(false)
const traceOpen = ref(false), trace = ref(null), traceRun = ref(null)

function formatCost(usd) {
  if (usd == null || usd === '' || (rate.value ?? metrics.value?.usd_to_cny_rate) == null) return '暂不可用'
  const amount = Number(usd) * Number(rate.value ?? metrics.value?.usd_to_cny_rate)
  if (!Number.isFinite(amount) || amount < 0) return '暂不可用'
  if (amount > 0 && amount < 0.000001) return '<¥0.000001'
  return `¥${amount.toLocaleString('zh-CN', { minimumFractionDigits: 2, maximumFractionDigits: 6 })}`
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

async function refresh() {
  loading.value = true
  try {
    const requests = [loadRuns()]
    if (admin) requests.push(
      agentMetrics().then(data => { metrics.value = data; metricsError.value = false }).catch(() => { metricsError.value = true }),
    )
    await Promise.all(requests)
  } catch { ElMessage.error('助手监控数据暂不可用') } finally { loading.value = false }
}

const route = useRoute()
onMounted(() => {
  refresh()
  if (admin && typeof route.query.run_id === 'string') openTrace({ id: route.query.run_id })
})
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
