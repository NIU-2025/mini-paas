<script setup>
import { onUnmounted, ref } from 'vue'
import { ElMessage } from 'element-plus'
import { getAdminMonitoringOverview, getAdminNodeDetail, getAdminNamespacePods } from '../../api/monitoring'
import { useMonitoring } from '../../composables/useMonitoring'
import { formatCpu, formatMemory, formatPercent } from '../../utils/monitoring'
import MonitoringPods from '../../components/MonitoringPods.vue'
const { data, loading, error, lastSuccess, refresh } = useMonitoring(getAdminMonitoringOverview)
const drawer = ref(false), detail = ref(null), detailTitle = ref(''), detailLoading = ref(false)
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
<p>
<router-link to="/">返回首页</router-link>
</p>
<h1>集群监控</h1>
<el-button :loading="loading" @click="refresh">手动刷新</el-button>
<p>每 30 秒刷新 · 最后成功采集：{{ lastSuccess || '尚无' }}</p>
<el-alert v-if="error" title="刷新失败，当前展示上一次成功数据" type="error" :closable="false" />
<template v-if="data">
<el-alert v-if="!data.metrics_available" title="Metrics Server 暂时不可用，部分实际使用量不可获取" type="warning" :closable="false" />
<el-card>
<h2>集群概览</h2>
<p>Node：{{ data.cluster.node_count }}　 Ready：{{ data.cluster.ready_node_count }}　 NotReady：{{ data.cluster.not_ready_node_count }}　 活跃 Pod：{{ data.cluster.active_pod_count }}</p>
<p>集群 Pod 状态：<span v-for="(count, phase) in data.pod_phase_counts" :key="phase">{{ phase }}：{{ count }}　</span></p>
<p>CPU Capacity：{{ formatCpu(data.cluster.cpu_capacity_millicores) }}　 Allocatable：{{ formatCpu(data.cluster.cpu_allocatable_millicores) }}　 Requests：{{ formatCpu(data.cluster.cpu_requests_millicores) }}（{{ formatPercent(data.cluster.cpu_requests_percent) }}）　 Usage：{{ formatCpu(data.cluster.cpu_usage_millicores) }}（{{ formatPercent(data.cluster.cpu_usage_percent) }}）</p>
<p>Memory Capacity：{{ formatMemory(data.cluster.memory_capacity_bytes) }}　 Allocatable：{{ formatMemory(data.cluster.memory_allocatable_bytes) }}　 Requests：{{ formatMemory(data.cluster.memory_requests_bytes) }}（{{ formatPercent(data.cluster.memory_requests_percent) }}）　 Usage：{{ formatMemory(data.cluster.memory_usage_bytes) }}（{{ formatPercent(data.cluster.memory_usage_percent) }}）</p>
<p>Usage 表示实际使用量，相对 Capacity；Requests 是 Pod 声明的请求，相对 Allocatable。{{ data.cluster.requests_estimated ? '部分 Requests 为估算。' : '' }}</p>
</el-card>
<el-card>
<h2>Node</h2>
<el-table :data="data.nodes">
<el-table-column prop="name" label="Node" min-width="140" />
<el-table-column prop="internal_ip" label="内部 IP" min-width="130" />
<el-table-column label="状态" width="110">
<template #default="{row}">{{ row.ready ? 'Ready' : 'NotReady' }}</template>
</el-table-column>
<el-table-column label="调度" width="100">
<template #default="{row}">{{ row.unschedulable ? '已 cordon' : '可调度' }}</template>
</el-table-column>
<el-table-column prop="pod_count" label="Pod" width="70" />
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
<h2>用户工作空间</h2>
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
<el-drawer v-model="drawer" :title="detailTitle" size="85%">
<div v-loading="detailLoading">
<template v-if="detail">
<template v-if="detail.node">
<p>Capacity：{{ formatCpu(detail.node.cpu_capacity_millicores) }} / {{ formatMemory(detail.node.memory_capacity_bytes) }}</p>
<p>Allocatable：{{ formatCpu(detail.node.cpu_allocatable_millicores) }} / {{ formatMemory(detail.node.memory_allocatable_bytes) }}</p>
<p>Requests{{ detail.node.requests_estimated ? '（估算）' : '' }}：{{ formatCpu(detail.node.cpu_requests_millicores) }} / {{ formatMemory(detail.node.memory_requests_bytes) }}</p>
<p>Usage：{{ formatCpu(detail.node.cpu_usage_millicores) }} / {{ formatMemory(detail.node.memory_usage_bytes) }}</p>
</template>
<MonitoringPods :pods="detail.pods" />
</template>
</div>
</el-drawer>
</main>
</template>
<style scoped>main{max-width:1500px;margin:40px auto;padding:0 20px}.el-card,.el-alert{margin-top:16px} h2{font-size:20px}</style>
