<script setup>
import { computed, ref } from 'vue'
import { formatCpu, formatMemory, collectedAt } from '../utils/monitoring'
import MonitoringEvidence from './MonitoringEvidence.vue'
import MonitoringTrends from './MonitoringTrends.vue'
const props = defineProps({ pods: { type: Array, default: () => [] }, admin: Boolean })
const selected = ref(null)
const evidence = computed(() => ({ ...selected.value, admin: props.admin }))
const rows = computed(() => [...props.pods].sort((a, b) => Number(b.abnormal) - Number(a.abnormal)))
const current = computed(() => rows.value.find(p => p.name === selected.value?.name && p.namespace === selected.value?.namespace))
</script>

<template>
  <el-table :data="rows" @row-click="row => selected = row" empty-text="暂无 Pod">
    <el-table-column label="Pod" min-width="200">
      <template #default="{ row }"><el-button link type="primary" @click.stop="selected = row">{{ row.name }}</el-button></template>
    </el-table-column>
    <el-table-column v-if="admin" prop="namespace" label="Namespace" min-width="130" />
    <el-table-column label="状态" min-width="145">
      <template #default="{ row }">
        <el-tag :type="row.abnormal == null ? 'info' : !row.abnormal ? 'success' : row.phase === 'Pending' && !row.reason ? 'warning' : 'danger'" size="small">{{ row.reason || row.phase || '未知' }}</el-tag>
      </template>
    </el-table-column>
    <el-table-column label="就绪" width="76"><template #default="{row}">{{ row.ready == null ? '未知' : row.ready ? '是' : '否' }}</template></el-table-column>
    <el-table-column label="CPU 使用" min-width="108"><template #default="{row}">{{ formatCpu(row.cpu_usage_millicores) }}</template></el-table-column>
    <el-table-column label="内存使用" min-width="120"><template #default="{row}">{{ formatMemory(row.memory_usage_bytes) }}</template></el-table-column>
    <el-table-column prop="restart_count" label="重启" width="70" />
    <el-table-column prop="node_name" label="节点" min-width="125" />
    <el-table-column label="CPU 请求" min-width="110"><template #default="{row}">{{ formatCpu(row.cpu_requests_millicores) }}{{ row.requests_estimated ? '（估算）' : '' }}</template></el-table-column>
    <el-table-column label="内存请求" min-width="120"><template #default="{row}">{{ formatMemory(row.memory_requests_bytes) }}</template></el-table-column>
    <el-table-column label="创建时间" min-width="180"><template #default="{row}">{{ collectedAt(row.created_at) }}</template></el-table-column>
  </el-table>
  <el-drawer append-to-body destroy-on-close :model-value="Boolean(selected)" @close="selected = null"
             :title="selected?.name" size="min(94%, 960px)">
    <template v-if="current">
      <p>{{ current.namespace }} · {{ current.node_name || '未调度' }} · {{ current.phase }} · 重启 {{ current.restart_count }} 次</p>
      <el-table :data="current.containers" size="small">
        <el-table-column prop="name" label="容器" />
        <el-table-column prop="state" label="状态" />
        <el-table-column label="就绪"><template #default="{row}">{{ row.ready == null ? '未知' : row.ready ? '是' : '否' }}</template></el-table-column>
        <el-table-column prop="reason" label="当前原因" />
        <el-table-column prop="last_reason" label="上次终止原因" />
        <el-table-column prop="restarts" label="重启" />
      </el-table>
      <MonitoringTrends v-if="!admin" scope="pod" :name="current.name" />
      <MonitoringEvidence :key="current.namespace + '/' + current.name" :target="evidence" />
    </template>
    <el-empty v-else description="该 Pod 已不在当前列表中" />
  </el-drawer>
</template>
<style scoped>
:deep(.el-tag) { max-width: 100%; height: auto; white-space: normal; line-height: 1.5; padding-block: 3px; }
:deep(.el-table__row) { cursor: pointer; }
.el-button { white-space: normal; word-break: break-all; text-align: left; }
</style>
