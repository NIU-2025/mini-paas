<script setup>
import { onMounted, onUnmounted, ref } from 'vue'
import { ElMessage } from 'element-plus'
import MonitoringTrends from '../../components/MonitoringTrends.vue'
import MonitoringEvidence from '../../components/MonitoringEvidence.vue'
import MonitoringIssues from '../../components/MonitoringIssues.vue'
import { getDisks, getComponents, getTargets, getAdminMonitoringOverview, getAdminNodeDetail, getAdminNamespacePods } from '../../api/monitoring'
import { useMonitoring } from '../../composables/useMonitoring'
import { formatCpu, formatMemory, formatPercent, collectedAt, sourceStatus } from '../../utils/monitoring'
import MonitoringPods from '../../components/MonitoringPods.vue'
import { checkLive, checkReady } from '../../api/health'
const { data, loading, error, lastSuccess, refresh } = useMonitoring(getAdminMonitoringOverview)
const trends = ref(null)
const { data: targets, error: targetsFailed, refresh: loadTargets } = useMonitoring(getTargets)
const { data: components, error: componentsFailed, refresh: loadComponents } = useMonitoring(getComponents)
const { data: disks, error: disksFailed, refresh: loadDisks } = useMonitoring(getDisks)
function refreshAll() {
  refresh()
  loadTargets()
  loadComponents()
  loadDisks()
  trends.value?.refresh()
}
const drawer = ref(false), detail = ref(null), detailTitle = ref(''), detailLoading = ref(false)
const backendHealth = ref('检查中'), databaseHealth = ref('检查中'), apiHealth = ref('检查中'), healthLoading = ref(false)
async function loadHealth() {
  if (healthLoading.value) return
  healthLoading.value = true
  try {
    try { await checkLive(); backendHealth.value = '正常' } catch { backendHealth.value = '不可用' }
    try { await checkReady(); databaseHealth.value = '已连接'; apiHealth.value = '成功' }
    catch { databaseHealth.value = '不可用或无法确认'; apiHealth.value = '失败' }
  } finally {
    healthLoading.value = false
  }
}
onMounted(loadHealth)
let controller
onUnmounted(() => controller?.abort())
async function showDetail(kind, name) {
  controller?.abort(); controller = new AbortController()
  const current = controller
  drawer.value = true; detail.value = null; detailLoading.value = true; detailTitle.value = `${kind === 'node' ? 'Node' : 'Namespace'}：${name}`
  try {
    const url = kind === 'node' ? getAdminNodeDetail : getAdminNamespacePods
    const response = await url(name, { signal: current.signal })
    if (controller === current) detail.value = response.data
  } catch (e) { if (e.code !== 'ERR_CANCELED') ElMessage.error('详情加载失败') }
  finally { if (controller === current) detailLoading.value = false }
}
</script>
<template>
  <main>
    <div class="page-heading">
      <div>
        <h1>集群监控</h1>
        <p>查看集群节点、资源请求和实际使用情况。</p>
      </div>
      <div class="page-actions">
        <el-button :loading="loading" @click="refreshAll">刷新数据</el-button>
      </div>
    </div>
    <p class="update-note">每 30 秒刷新 · 最后成功采集：{{ collectedAt(lastSuccess) }}
      · Kubernetes {{ sourceStatus(data?.sources?.kubernetes?.status) }}
      · Metrics Server {{ sourceStatus(data?.sources?.metrics_server?.status) }}
      · 采集目标接口 {{ sourceStatus(targetsFailed ? 'unavailable' : targets?.status) }}</p>
    <el-card class="health-card">
      <div class="health-heading">
        <h2>服务状态</h2>
        <el-button text :loading="healthLoading" @click="loadHealth">刷新</el-button>
      </div>
      <div class="health-items">
        <span>前端服务：正常</span>
        <span>后端服务：{{ backendHealth }}</span>
        <span>数据库：{{ databaseHealth }}</span>
        <span>API 健康检查：{{ apiHealth }}</span>
      </div>
    </el-card>
    <el-alert v-if="error" title="当前状态刷新失败，已有数据可能过期" type="error" :closable="false" />
    <el-skeleton v-if="loading && !data" :rows="6" animated />
    <template v-if="data">
      <el-alert v-for="message in data.warnings" :key="message" :title="message" type="warning" :closable="false" />
      <div class="cluster-stats">
        <div v-for="item in [{label:'节点总数',value:data.cluster.node_count},{label:'Ready 节点',value:data.cluster.ready_node_count},{label:'NotReady 节点',value:data.cluster.not_ready_node_count},{label:'异常 Pod',value:data.cluster.abnormal_pod_count},{label:'采集目标 DOWN',value:targetsFailed ? '未知' : (targets?.data?.down ?? '暂无数据')}]" :key="item.label" class="stat-card">
          <span>{{ item.label }}</span>
          <strong>{{ item.value }}</strong>
          <small>集群概况</small>
        </div>
      </div>
    </template>
    <MonitoringTrends ref="trends" scope="cluster" />
    <el-alert v-if="componentsFailed || disksFailed || targetsFailed" title="部分组件、磁盘或采集目标状态刷新失败" type="warning" :closable="false" />
    <template v-if="data">
      <el-card>
        <div class="section-intro">
          <h2>集群资源概览</h2>
          <p>Requests 为资源请求，Usage 为实际使用量。</p>
        </div>
        <p>集群 Pod 状态：<span v-for="(count, phase) in data.pod_phase_counts" :key="phase">{{ phase }}：{{ count }}　</span>
        </p>
        <div class="resource-grid">
          <div>
            <h3>CPU</h3>
            <p>Capacity <b>{{ formatCpu(data.cluster.cpu_capacity_millicores) }}</b>
            </p>
            <p>Allocatable <b>{{ formatCpu(data.cluster.cpu_allocatable_millicores) }}</b>
            </p>
            <p>Requests <b>{{ formatCpu(data.cluster.cpu_requests_millicores) }}（{{ formatPercent(data.cluster.cpu_requests_percent) }}）</b>
            </p>
            <p>Usage <b>{{ formatCpu(data.cluster.cpu_usage_millicores) }}（{{ formatPercent(data.cluster.cpu_usage_percent) }}）</b>
            </p>
          </div>
          <div>
            <h3>Memory</h3>
            <p>Capacity <b>{{ formatMemory(data.cluster.memory_capacity_bytes) }}</b>
            </p>
            <p>Allocatable <b>{{ formatMemory(data.cluster.memory_allocatable_bytes) }}</b>
            </p>
            <p>Requests <b>{{ formatMemory(data.cluster.memory_requests_bytes) }}（{{ formatPercent(data.cluster.memory_requests_percent) }}）</b>
            </p>
            <p>Usage <b>{{ formatMemory(data.cluster.memory_usage_bytes) }}（{{ formatPercent(data.cluster.memory_usage_percent) }}）</b>
            </p>
          </div>
        </div>
        <p class="metric-note">Usage 表示实际使用量，相对 Capacity；Requests 是 Pod 声明的请求，相对 Allocatable。{{ data.cluster.requests_estimated ? '部分 Requests 为估算。' : '' }}</p>
      </el-card>
      <el-card>
        <div class="section-intro">
          <h2>节点列表</h2>
          <p>节点状态与资源指标</p>
        </div>
        <el-table :data="data.nodes">
          <el-table-column prop="name" label="Node" min-width="140" />
          <el-table-column prop="internal_ip" label="内部 IP" min-width="130" />
          <el-table-column label="状态" width="110">
            <template #default="{row}">
              <el-tag :type="row.ready ? 'success' : 'danger'" size="small" effect="light">{{ row.ready ? 'Ready' : 'NotReady' }}</el-tag>
            </template>
          </el-table-column>
          <el-table-column label="调度" width="100">
            <template #default="{row}">{{ row.unschedulable ? '已 cordon' : '可调度' }}</template>
          </el-table-column>
          <el-table-column prop="pod_count" label="Pod" width="70" />
          <el-table-column label="根分区使用率" width="122">
            <template #default="{row}">{{ disksFailed || disks?.data?.[row.name] == null ? '暂无数据' : formatPercent(disks.data[row.name]) }}</template>
          </el-table-column>
          <el-table-column label="CPU Usage / %" min-width="150">
            <template #default="{row}">{{ formatCpu(row.cpu_usage_millicores) }} / {{ formatPercent(row.cpu_usage_percent) }}</template>
          </el-table-column>
          <el-table-column label="CPU Requests / %" min-width="160">
            <template #default="{row}">{{ formatCpu(row.cpu_requests_millicores) }}{{ row.requests_estimated ? '（估算）' : '' }} / {{ formatPercent(row.cpu_requests_percent) }}</template>
          </el-table-column>
          <el-table-column label="Memory Usage / %" min-width="170">
            <template #default="{row}">{{ formatMemory(row.memory_usage_bytes) }} / {{ formatPercent(row.memory_usage_percent) }}</template>
          </el-table-column>
          <el-table-column label="Memory Requests / %" min-width="180">
            <template #default="{row}">{{ formatMemory(row.memory_requests_bytes) }}{{ row.requests_estimated ? '（估算）' : '' }} / {{ formatPercent(row.memory_requests_percent) }}</template>
          </el-table-column>
          <el-table-column label="详情" width="75">
            <template #default="{row}">
              <el-button link @click="showDetail('node', row.name)">查看</el-button>
            </template>
          </el-table-column>
        </el-table>
      </el-card>
      <el-card>
        <div class="section-intro">
          <h2>用户工作空间</h2>
          <p>Namespace 状态及资源请求与使用情况</p>
        </div>
        <el-table :data="data.namespaces">
          <el-table-column prop="username" label="用户" min-width="110" />
          <el-table-column prop="namespace_name" label="Namespace" min-width="130" />
          <el-table-column prop="namespace_status" label="初始化" width="100" />
          <el-table-column label="存在" width="70">
            <template #default="{row}">{{ row.namespace_exists ? '是' : '否' }}</template>
          </el-table-column>
          <el-table-column label="Pod / R / P / F" min-width="150">
            <template #default="{row}">{{ row.pod_count }} / {{ row.running_pod_count }} / {{ row.pending_pod_count }} / {{ row.failed_pod_count }}</template>
          </el-table-column>
          <el-table-column label="CPU Requests / Usage" min-width="180">
            <template #default="{row}">{{ formatCpu(row.cpu_requests_millicores) }}{{ row.requests_estimated ? '（估算）' : '' }} / {{ formatCpu(row.cpu_usage_millicores) }}</template>
          </el-table-column>
          <el-table-column label="Memory Requests / Usage" min-width="210">
            <template #default="{row}">{{ formatMemory(row.memory_requests_bytes) }}{{ row.requests_estimated ? '（估算）' : '' }} / {{ formatMemory(row.memory_usage_bytes) }}</template>
          </el-table-column>
          <el-table-column label="详情" width="75">
            <template #default="{row}">
              <el-button link :disabled="!row.namespace_exists" @click="showDetail('namespace', row.namespace_name)">查看</el-button>
            </template>
          </el-table-column>
        </el-table>
      </el-card>
    </template>
    <MonitoringIssues :overview="data" :components="componentsFailed ? null : components" :targets="targetsFailed ? null : targets" @node="name => showDetail('node', name)" />
    <el-drawer destroy-on-close v-model="drawer" :title="detailTitle" size="85%">
      <div v-loading="detailLoading">
        <template v-if="detail">
          <template v-if="detail.node">
            <p>Capacity：{{ formatCpu(detail.node.cpu_capacity_millicores) }} / {{ formatMemory(detail.node.memory_capacity_bytes) }}</p>
            <p>Allocatable：{{ formatCpu(detail.node.cpu_allocatable_millicores) }} / {{ formatMemory(detail.node.memory_allocatable_bytes) }}</p>
            <p>Requests{{ detail.node.requests_estimated ? '（估算）' : '' }}：{{ formatCpu(detail.node.cpu_requests_millicores) }} / {{ formatMemory(detail.node.memory_requests_bytes) }}</p>
            <p>Usage：{{ formatCpu(detail.node.cpu_usage_millicores) }} / {{ formatMemory(detail.node.memory_usage_bytes) }}</p>
            <el-table :data="detail.node.conditions" size="small">
              <el-table-column prop="type" label="节点条件" min-width="150" />
              <el-table-column prop="status" label="状态" width="90" />
              <el-table-column prop="reason" label="原因" min-width="160" />
              <el-table-column prop="message" label="说明" min-width="220" />
            </el-table>
            <MonitoringTrends scope="node" :name="detail.node.name" />
            <MonitoringEvidence :target="{ node: detail.node.name }" />
          </template>
          <MonitoringPods admin :pods="detail.pods" />
        </template>
      </div>
    </el-drawer>
  </main>
</template>
<style scoped>
.update-note {
  font-size: 12px;
  color: var(--text-secondary);
  margin: -8px 0 20px;
}
.el-card,.el-alert {
  margin-top: 16px;
}
.cluster-stats {
  display: grid;
  grid-template-columns: repeat(5,minmax(0,1fr));
  gap: 16px;
  margin-top: 16px;
}
.section-intro h2 {
  font-size: 15px;
  margin: 8px 0 0;
}
.section-intro p {
  font-size: 12px;
  color: var(--text-secondary);
  margin: 8px 0 20px;
}
.resource-grid {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 16px;
}
.resource-grid>div {
  background: var(--surface-muted);
  border: 1px solid #eef1f6;
  border-radius: 9px;
  padding: 16px;
}
.resource-grid h3 {
  font-size: 13px;
  margin: 0 0 13px;
}
.resource-grid p {
  display: flex;
  justify-content: space-between;
  gap: 8px;
  font-size: 12px;
  color: var(--text-secondary);
}
.resource-grid b {
  font-weight: 600;
  color: #42516a;
  text-align: right;
}
.metric-note {
  font-size: 12px;
  color: var(--text-secondary);
  line-height: 1.6;
}
.health-heading {
  display: flex;
  align-items: center;
  justify-content: space-between;
}
.health-heading h2 {
  font-size: 15px;
  margin: 0;
}
.health-items {
  display: flex;
  flex-wrap: wrap;
  gap: 12px 24px;
  color: var(--text-secondary);
  font-size: 12px;
}
@media(max-width:1000px) {
  .cluster-stats {
    grid-template-columns: repeat(2,1fr);
  }
}
@media(max-width:767px) {
  .stat-card {
    padding: 18px;
  }
  .stat-card strong {
    font-size: 23px;
  }
  .resource-grid {
    grid-template-columns: 1fr;
  }
}
</style>
