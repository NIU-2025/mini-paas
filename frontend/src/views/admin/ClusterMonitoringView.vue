<script setup>
import { computed, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import MonitoringTrends from '../../components/MonitoringTrends.vue'
import MonitoringGauges from '../../components/MonitoringGauges.vue'
import MonitoringAllocation from '../../components/MonitoringAllocation.vue'
import MonitoringEvidence from '../../components/MonitoringEvidence.vue'
import MonitoringIssues from '../../components/MonitoringIssues.vue'
import MonitoringPods from '../../components/MonitoringPods.vue'
import NavIcon from '../../components/NavIcon.vue'
import { getDisks, getComponents, getTargets, getAdminMonitoringOverview, getAdminNodeDetail, getAdminNamespacePods } from '../../api/monitoring'
import { useMonitoring, useSelection } from '../../composables/useMonitoring'
import { formatCpu, formatMemory, formatPercent, collectedAt, sourceStatus, combinedStatus, runningByNode } from '../../utils/monitoring'

const router = useRouter()
const { data, loading, error, lastSuccess, refresh } = useMonitoring(getAdminMonitoringOverview, 120000)
const { data: targets, error: targetsFailed, refresh: loadTargets } = useMonitoring(getTargets, 120000)
const { data: components, error: componentsFailed, refresh: loadComponents } = useMonitoring(getComponents, 120000)
const { data: disks, error: disksFailed, refresh: loadDisks } = useMonitoring(getDisks, 120000)
const trends = ref(null)
const trendStatus = ref()
const selected = ref('')
const scope = ref(null)
const nodes = computed(() => data.value?.nodes || [])
const resource = computed(() => selected.value ? nodes.value.find(n => n.name === selected.value) : data.value?.cluster)
const running = computed(() => runningByNode(data.value))
watch(nodes, list => {
  if (selected.value && !list.some(n => n.name === selected.value)) selected.value = ''
})
function choose(name) {
  selected.value = name
  scope.value?.scrollIntoView({ block: 'start', behavior: 'smooth' })
}
function refreshAll() {
  refresh()
  loadTargets()
  loadComponents()
  loadDisks()
  trends.value?.refresh()
}

const sources = computed(() => {
  const overview = data.value?.sources
  return {
    Kubernetes: combinedStatus([error.value ? 'unavailable' : overview?.kubernetes?.status ?? (data.value ? 'available' : undefined),
      componentsFailed.value ? 'unavailable' : components.value?.status]),
    'Metrics Server': error.value ? 'unavailable' : overview?.metrics_server?.status ??
      (data.value ? (data.value.metrics_available ? 'available' : 'unavailable') : undefined),
    Prometheus: combinedStatus([targetsFailed.value ? 'unavailable' : targets.value?.status,
      disksFailed.value ? 'unavailable' : disks.value?.status, trendStatus.value])
  }
})
const health = computed(() => {
  const cluster = data.value?.cluster
  const target = targets.value?.data
  const counts = data.value?.pod_phase_counts
  const cards = [
    { label: '节点健康', icon: 'cluster', value: cluster?.ready_node_count, total: cluster?.node_count, bad: cluster?.not_ready_node_count > 0 },
    { label: '运行 Pod', icon: 'images', value: counts ? (counts.Running ?? 0) : null, total: cluster?.pod_count,
      to: { path: '/admin/workloads', query: { category: 'all', status: 'normal' } } },
    { label: '异常 Pod', icon: 'warning', value: cluster?.abnormal_pod_count, bad: cluster?.abnormal_pod_count > 0,
      to: { path: '/admin/workloads', query: { category: 'abnormal' } } },
    { label: 'Prometheus DOWN', icon: 'target', value: target?.down, bad: target?.down > 0 }
  ]
  return cards
})
function openCard(item) {
  if (item.to) router.push(item.to)
}
function abnormal(ns) {
  return !ns.namespace_exists || ns.namespace_status !== 'ready' || ns.abnormal_pod_count > 0
}
const namespaces = computed(() => [...(data.value?.namespaces || [])].sort((a, b) => Number(abnormal(b)) - Number(abnormal(a))))
const detailTarget = ref(null)
const { result: detail, loading: detailLoading, failed: detailFailed, refresh: retry } = useSelection(
  () => detailTarget.value,
  ({ kind, name }, signal) => (kind === 'node' ? getAdminNodeDetail : getAdminNamespacePods)(name, { signal })
)
const eventTarget = computed(() => detail.value?.node ? { node: detail.value.node.name } : null)
function showDetail(kind, name) {
  detailTarget.value = { kind, name }
}
</script>

<template>
  <main class="cluster">
    <header class="page-heading">
      <div>
        <h1>集群监控</h1>
        <p>集群资源运行状态与节点健康情况。</p>
      </div>
      <div class="page-actions">
        <span class="monitor-note">最后更新 {{ collectedAt(lastSuccess) }}</span>
        <el-button type="primary" :loading="loading || trends?.loading" @click="refreshAll">
          <NavIcon v-if="!loading && !trends?.loading" name="refresh" />刷新数据
        </el-button>
      </div>
    </header>
    <div class="sources">
      <span v-for="(status, label) in sources" :key="label" :class="status">
        {{ label }}<b>{{ status ? sourceStatus(status) : '检测中' }}</b>
      </span>
      <small class="monitor-note">概览每 2 分钟刷新 · 趋势每 3 分钟刷新</small>
    </div>
    <el-alert v-if="error" :title="data ? '集群概览刷新失败，展示上次成功的数据' : '集群概览加载失败，请刷新重试'" type="error" :closable="false" />
    <el-alert v-for="message in data?.warnings" :key="message" :title="message" type="warning" :closable="false" />
    <el-alert v-if="componentsFailed || disksFailed || targetsFailed" title="组件、根分区或采集目标刷新失败，已有数据可能过期" type="warning" :closable="false" />
    <nav class="cluster-sections" aria-label="集群监控分区"><a href="#cluster-health">健康概览</a><a href="#cluster-resources">资源使用</a><a href="#cluster-nodes">节点分布</a><a v-if="data" href="#cluster-workspaces">工作空间</a><a href="#cluster-issues">异常与组件</a></nav>
    <div id="cluster-health" class="health" aria-label="集群健康概览">
      <article v-for="item in health" :key="item.label" class="monitor-panel"
               :class="{ bad: item.bad, unknown: item.value == null, 'is-link': !!item.to }"
               :role="item.to ? 'button' : undefined" :tabindex="item.to ? 0 : undefined"
               :aria-label="item.to ? `查看${item.label}` : undefined"
               @click="openCard(item)"
               @keydown.enter.prevent="openCard(item)" @keydown.space.prevent="openCard(item)">
        <div>
          <span>{{ item.label }}</span>
          <div v-if="item.value != null" class="count">
            <strong>{{ item.value }}</strong><span v-if="item.total != null"> / {{ item.total }}</span>
          </div>
          <div v-else class="missing">{{ loading ? '加载中' : '暂无指标' }}</div>
          <small v-if="item.to" class="card-link-hint">查看详情 →</small>
        </div>
        <NavIcon :name="item.icon" />
      </article>
    </div>

    <div id="cluster-resources" ref="scope" class="scope">
      <MonitoringTrends ref="trends" :scope="selected ? 'node' : 'cluster'" :name="selected" @status="trendStatus = $event">
        <template #controls>
          <div class="selector">
            <h2 class="section-title">资源使用</h2>
            <el-select v-model="selected" aria-label="监控对象" :empty-values="[null, undefined]" placeholder="整个集群">
              <el-option value="" label="整个集群" />
              <el-option v-for="node in nodes" :key="node.name" :value="node.name" :label="node.name" />
            </el-select>
          </div>
        </template>
        <template #summary="{ samples, loading: pending }">
          <MonitoringGauges :samples="samples" :capacity="resource" :name="selected" :loading="pending" />
        </template>
      </MonitoringTrends>
    </div>
    <MonitoringAllocation v-if="resource" :resource="resource" :name="selected" />
    <section id="cluster-nodes" class="distribution">
      <header class="monitor-header">
        <h2 class="section-title">节点资源分布</h2>
        <span class="monitor-note">CPU、内存取自 Metrics Server · 根分区取自 Prometheus</span>
      </header>
      <el-skeleton v-if="loading && !data" animated :rows="3" />
      <div v-else-if="nodes.length" class="monitor-grid-cards">
        <article v-for="node in nodes" :key="node.name" class="monitor-panel node-card" :class="{ chosen: selected === node.name }">
          <header class="monitor-header">
            <button class="node-button" :aria-pressed="selected === node.name" @click="choose(node.name)">{{ node.name }}</button>
            <el-tag :type="node.ready ? 'success' : 'danger'" size="small">{{ node.ready ? 'Ready' : 'NotReady' }}</el-tag>
          </header>
          <p class="monitor-note">{{ node.internal_ip || '无内部 IP' }} · {{ node.unschedulable ? '已禁止调度' : '可调度' }}</p>
          <dl>
            <div><dt>CPU 使用</dt><dd>{{ formatCpu(node.cpu_usage_millicores) }}</dd></div>
            <div><dt>内存使用</dt><dd>{{ formatMemory(node.memory_usage_bytes) }}</dd></div>
            <div><dt>根分区</dt><dd>{{ disks?.data?.[node.name] == null ? '暂无指标' : formatPercent(disks.data[node.name]) }}</dd></div>
          </dl>
          <footer class="monitor-header">
            <span class="monitor-note">运行 Pod <b>{{ running.get(node.name) ?? '未知' }}</b></span>
            <el-button type="primary" link @click="showDetail('node', node.name)">节点详情 →</el-button>
          </footer>
        </article>
      </div>
      <div v-else class="empty-hint">{{ error ? '节点数据暂不可用' : '暂无节点' }}</div>
    </section>

    <section v-if="data" id="cluster-workspaces" class="table-surface">
      <div class="table-heading">
        <h2>用户工作空间</h2>
        <span>异常优先 · {{ namespaces.length }} 个命名空间记录</span>
      </div>
      <el-table :data="namespaces" size="small" empty-text="暂无工作空间">
        <el-table-column prop="username" label="用户" min-width="92" />
        <el-table-column prop="namespace_name" label="命名空间" min-width="106" />
        <el-table-column label="初始化 / 存在" min-width="126">
          <template #default="{row}">
            <el-tag :type="abnormal(row) ? 'warning' : 'success'" size="small">
              {{ ({ready:'就绪', failed:'失败', pending:'等待中'})[row.namespace_status] || row.namespace_status }} / {{ row.namespace_exists ? '是' : '否' }}
            </el-tag>
          </template>
        </el-table-column>
        <el-table-column label="Pod 总数 / 运行 / 等待 / 失败" min-width="184">
          <template #default="{row}">{{ row.pod_count }} / {{ row.running_pod_count }} / {{ row.pending_pod_count }} / {{ row.failed_pod_count }}</template>
        </el-table-column>
        <el-table-column label="CPU 申请 / 使用" min-width="170">
          <template #default="{row}">{{ row.requests_estimated ? '约 ' : '' }}{{ formatCpu(row.cpu_requests_millicores) }} / {{ formatCpu(row.cpu_usage_millicores) }}</template>
        </el-table-column>
        <el-table-column label="内存申请 / 使用" min-width="210">
          <template #default="{row}">{{ row.requests_estimated ? '约 ' : '' }}{{ formatMemory(row.memory_requests_bytes) }} / {{ formatMemory(row.memory_usage_bytes) }}</template>
        </el-table-column>
        <el-table-column label="详情" width="72" fixed="right">
          <template #default="{row}"><div class="table-actions"><el-button link type="primary" :disabled="!row.namespace_exists" @click="showDetail('namespace', row.namespace_name)">查看</el-button></div></template>
        </el-table-column>
      </el-table>
    </section>
    <div id="cluster-issues"><MonitoringIssues :overview="data" :components="components" :targets="targets" @node="name => showDetail('node', name)" /></div>
    <el-drawer append-to-body destroy-on-close :model-value="Boolean(detailTarget)" @close="detailTarget = null"
               :title="(detailTarget?.kind === 'node' ? '节点 · ' : '命名空间 · ') + (detailTarget?.name || '')" size="min(92%, 1160px)">
      <el-skeleton v-if="detailLoading" animated :rows="6" />
      <el-empty v-else-if="detailFailed" description="详情加载失败"><el-button @click="retry">重新加载</el-button></el-empty>
      <template v-else-if="detail">
        <template v-if="detail.node">
          <MonitoringAllocation :resource="detail.node" :name="detail.node.name" />
          <p class="monitor-note">Metrics Server 使用量 · CPU {{ formatCpu(detail.node.cpu_usage_millicores) }} · 内存 {{ formatMemory(detail.node.memory_usage_bytes) }}</p>
          <el-table :data="detail.node.conditions" size="small" empty-text="暂无节点条件">
            <el-table-column prop="type" label="节点条件" min-width="150" />
            <el-table-column prop="status" label="状态" width="90" />
            <el-table-column prop="reason" label="原因" min-width="160" />
            <el-table-column prop="message" label="说明" min-width="220" />
          </el-table>
          <MonitoringEvidence :target="eventTarget" />
        </template>
        <h2 class="section-title">Pod 列表</h2>
        <MonitoringPods admin :pods="detail.pods" />
      </template>
    </el-drawer>
  </main>
</template>

<style scoped>
.cluster-sections { display:flex; flex-wrap:wrap; gap:8px; margin:16px 0; }
.cluster-sections a { padding:8px 12px; border:1px solid var(--border); border-radius:8px; background:var(--surface); color:var(--text-secondary); text-decoration:none; font-size:12px; }
.cluster-sections a:hover { color:var(--primary); border-color:var(--primary); }
.cluster { container-type: inline-size; font-variant-numeric: tabular-nums; }
.page-heading { align-items: center; margin-bottom: 14px; }
.page-actions { gap: 14px; }
.page-actions svg { width: 16px; height: 16px; margin-right: 7px; }
.sources, .sources span { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; }
.sources { margin-bottom: 16px; }
.sources span { background: var(--surface); border: 1px solid var(--border); padding: 5px 10px; border-radius: 20px; font-size: 12px; color: var(--text-secondary); }
.sources span::before { content: ''; background: var(--tone, var(--info)); border-radius: 100%; width: 7px; height: 7px; }
.sources b { color: var(--tone); font-weight: 550; }
.sources small { margin-left: auto; }
.available { --tone: var(--success); }
.partial { --tone: var(--warning); }
.unavailable { --tone: var(--danger); }
.el-alert { margin-bottom: 12px; }
.health { display: grid; grid-template-columns: repeat(4,minmax(0,1fr)); gap: var(--panel-gap); }
.health article { display: flex; justify-content: space-between; align-items: center; color: var(--text-secondary); font-size: 13px; --tone: var(--success); --tint: var(--success-soft); }
.health article.bad { --tone: var(--danger); --tint: var(--danger-soft); }
.health article.unknown { --tone: var(--text-disabled); --tint: var(--surface-muted); }
.health article.is-link { cursor: pointer; transition: border-color .18s, box-shadow .18s, transform .18s; }
.health article.is-link:hover { border-color: var(--primary); box-shadow: var(--panel-shadow-hover); transform: translateY(-2px); }
.health article.is-link:focus-visible { outline: 2px solid var(--primary); outline-offset: 2px; }
.health article.is-link:active { transform: translateY(0); }
.card-link-hint { display: inline-block; margin-top: 7px; color: var(--primary); font-size: 11px; font-weight: 600; letter-spacing: .02em; }
.health svg { width: 40px; height: 40px; padding: 9px; border-radius: 12px; background: var(--tint); color: var(--tone); flex: none; }
.count, .missing { margin-top: 7px; font-size: 16px; }
.count strong { color: var(--tone); font-size: 30px; line-height: 1.12; letter-spacing: -.03em; }
.scope { scroll-margin-top: 18px; }
.selector { display: flex; align-items: center; gap: 14px; }
.selector .el-select { width: 200px; }
.distribution, .table-surface { margin-top: var(--section-gap); }
.distribution > header { margin-bottom: 14px; }
.node-card { position: relative; transition: border-color .18s, box-shadow .18s; }
.node-card:hover { border-color: #b9b3f7; box-shadow: var(--panel-shadow-hover); }
.node-card.chosen { border-color: var(--primary); box-shadow: 0 0 0 2px rgb(91 76 240 / 12%); }
.node-card.chosen .node-button { color: var(--primary); }
.node-button { max-width: 100%; background: transparent; color: var(--text-primary); cursor: pointer; border: 0; padding: 0; font-size: 16px; font-weight: 600; overflow-wrap: anywhere; text-align: left; }
.node-button::after { content: ''; position: absolute; inset: 0; border-radius: var(--panel-radius); }
.node-card p { margin: 6px 0 16px; overflow-wrap: anywhere; }
.node-card dl { display: flex; justify-content: space-between; flex-wrap: wrap; gap: 12px; }
.node-card dt { font-size: 12px; color: var(--text-secondary); }
.node-card dd { margin: 6px 0 0; font-weight: 600; }
.node-card footer { border-top: 1px solid var(--border); padding-top: 12px; }
.node-card footer .el-button { position: relative; }
@container (max-width: 960px) {
  .health article { padding: 15px; }
  .health svg { width: 32px; height: 32px; padding: 6px; }
}
@container (max-width: 800px) {
  .health { grid-template-columns: repeat(2,minmax(0,1fr)); }
  .sources small { margin-left: 0; }
  .page-heading { align-items: flex-start; }
  .page-actions { gap: 8px; }
}
@container (max-width: 450px) {
  .health svg { display: none; }
  .health article { padding: 12px; }
  .health article:last-child { font-size: 12px; }
  .selector .el-select { width: 175px; }
  .table-heading { padding: 14px; flex-wrap: wrap; }
}
</style>
