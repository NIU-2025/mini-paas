<script setup>
import { ref, computed } from 'vue'
import MonitoringEvidence from './MonitoringEvidence.vue'
import MonitoringPods from './MonitoringPods.vue'
import { collectedAt, sourceStatus } from '../utils/monitoring'
const props = defineProps({ overview: Object, components: Object, targets: Object })
const emit = defineEmits(['node'])
const selected = ref(null)
const rows = computed(() => [...(props.components?.data || [])].sort((a, b) => Number(a.healthy === true) - Number(b.healthy === true)))
const unhealthy = computed(() => rows.value.filter(c => c.healthy !== true).length)
const nodes = computed(() => props.overview?.nodes?.filter(n => n.ready !== true) || [])
const targetRows = computed(() => [...(props.targets?.data?.items || [])].sort((a, b) => Number(b.health === 'down') - Number(a.health === 'down')))
const issues = computed(() => {
  const overview = props.overview
  if (!overview || !Array.isArray(overview.nodes) || overview.cluster?.abnormal_pod_count == null || !Array.isArray(overview.pending_pvcs)) return null
  return nodes.value.length + overview.cluster.abnormal_pod_count + overview.pending_pvcs.length
})

function reason(row) {
  if (row.healthy) return ''
  if (!row.pods.length) return '未发现 Pod 或状态未知'
  for (const pod of row.pods) {
    if (!pod.ready) return pod.containers.find(c => !c.ready && c.reason)?.reason || (pod.phase === 'Running' ? '容器尚未就绪' : pod.phase)
  }
  return '控制器就绪副本不足'
}
</script>

<template>
  <section class="monitor-panel issues">
    <h2 class="section-title">异常与系统组件</h2>
    <el-collapse>
      <el-collapse-item name="resources">
        <template #title><strong>异常资源</strong><span :class="{ danger: issues }">{{ issues == null ? '数据不完整' : issues + ' 个异常' }}</span></template>
        <p v-if="!overview">暂无资源状态</p>
        <p v-else-if="!overview.pending_pvcs">PVC 状态暂不可用</p>
        <el-button v-for="item in nodes" :key="item.name" link type="danger" @click="emit('node', item.name)">{{ item.name }} · {{ item.ready == null ? '状态未知' : 'NotReady' }}</el-button>
        <p v-for="item in overview?.pending_pvcs" :key="item.namespace + '/' + item.name">PVC Pending · {{ item.namespace }}/{{ item.name }}</p>
        <MonitoringPods v-if="overview?.abnormal_pods?.length" admin :pods="overview.abnormal_pods" />
        <p v-else-if="overview && !overview.abnormal_pods">异常 Pod 数据暂不可用</p>
        <p v-else-if="overview">当前未发现异常 Pod</p>
      </el-collapse-item>
      <el-collapse-item name="components">
        <template #title><strong>Kubernetes 系统组件</strong><span :class="{ danger: unhealthy }">{{ components?.data ? unhealthy + ' 个异常或未确认' : '暂无数据' }}</span></template>
        <p>状态采集 · {{ collectedAt(components?.collected_at) }} · {{ sourceStatus(components?.status) }}</p>
        <p v-for="message in components?.warnings" :key="message">{{ message }}</p>
        <details v-for="row in rows" :key="row.name">
          <summary>
            <el-tag size="small" :type="row.healthy === null ? 'info' : row.healthy ? 'success' : 'warning'">{{ row.healthy === null ? '未发现' : row.healthy ? '正常' : '异常' }}</el-tag>
            {{ row.name }} · 就绪 {{ row.pods.filter(p => p.ready).length }} / {{ row.pods.length }} 个 Pod
            <span v-if="!row.healthy" class="danger">{{ reason(row) }}</span>
          </summary>
          <p v-for="item in row.controllers" :key="item.namespace + item.name">
            {{ item.kind }} · {{ item.name }} · 就绪 {{ item.ready ?? '未知' }}/{{ item.desired ?? '未知' }}
          </p>
          <div v-for="pod in row.pods" :key="pod.name" class="component-pod">
            {{ pod.namespace }}/{{ pod.name }} · {{ pod.node }} · {{ pod.phase }} · {{ pod.ready ? '已就绪' : '未就绪' }} · 重启 {{ pod.restarts }} 次
            <el-button v-if="pod.namespace === 'kube-system'" link type="primary" @click="selected = { ...pod, component: true }">组件日志</el-button>
            <div v-for="c in pod.containers" :key="c.name">{{ c.name }} · {{ c.state }} {{ c.reason }} · {{ c.ready ? '已就绪' : '未就绪' }}</div>
          </div>
          <p v-for="(event, i) in row.events" :key="i">{{ collectedAt(event.time) }} · {{ event.object }} · {{ event.reason }} · {{ event.message }}</p>
        </details>
      </el-collapse-item>
      <el-collapse-item name="targets">
        <template #title><strong>Prometheus 采集目标</strong><span :class="{ danger: targets?.data?.down }">{{ targets?.data ? targets.data.down + ' DOWN / ' + targets.data.total + ' 个目标' : '暂无数据' }}</span></template>
        <p>{{ sourceStatus(targets?.status) }} · {{ collectedAt(targets?.collected_at) }}</p>
        <p v-for="message in targets?.warnings" :key="message">{{ message }}</p>
        <el-table :data="targetRows" empty-text="暂无数据" max-height="380" size="small">
          <el-table-column prop="job" label="任务 (Job)" min-width="155" />
          <el-table-column prop="instance" label="地址 (Instance)" min-width="160" />
          <el-table-column label="健康" width="90"><template #default="{row}"><el-tag :type="row.health === 'up' ? 'success' : 'danger'">{{ row.health }}</el-tag></template></el-table-column>
          <el-table-column label="最后采集" min-width="155"><template #default="{row}">{{ collectedAt(row.last_scrape) }}</template></el-table-column>
          <el-table-column prop="last_error" label="最近错误" min-width="180" />
        </el-table>
      </el-collapse-item>
    </el-collapse>
    <el-drawer append-to-body :model-value="Boolean(selected)" :title="selected?.name" @close="selected = null" size="min(94%, 920px)" destroy-on-close>
      <MonitoringEvidence v-if="selected" :key="selected.name" :target="selected" />
    </el-drawer>
  </section>
</template>
<style scoped>
.issues { margin-top: var(--section-gap); padding-bottom: 6px; }
h2 { margin-bottom: 14px; }
.issues :deep(.el-collapse) { border-bottom: 0; }
.issues :deep(.el-collapse-item__header) { gap: 12px; height: auto; min-height: 52px; line-height: 1.6; text-align: left; }
.issues :deep(.el-collapse-item:last-child .el-collapse-item__header) { border-bottom: 0; }
strong { font-size: 14px; }
strong + span { color: var(--text-secondary); font-size: 12px; }
.danger { color: var(--danger); }
summary span.danger { margin-left: 10px; }
details { padding: 10px; border-bottom: 1px solid var(--border); overflow-wrap: anywhere; }
summary { cursor: pointer; font-weight: 600; }
.el-tag { margin-right: 8px; }
.component-pod { padding: 8px; background: var(--surface-muted); margin-top: 6px; }
.component-pod div, p { color: var(--text-secondary); font-size: 12px; }
</style>
