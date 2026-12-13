<script setup>
import { ref, computed } from 'vue'
import MonitoringEvidence from './MonitoringEvidence.vue'
import MonitoringPods from './MonitoringPods.vue'
import { collectedAt, sourceStatus } from '../utils/monitoring'
const props = defineProps({ overview: Object, components: Object, targets: Object })
const emit = defineEmits(['node'])
const selected = ref(null)
const unhealthy = computed(() => props.components?.data?.filter(c => c.healthy !== true).length)
const nodes = computed(() => props.overview?.nodes?.filter(n => !n.ready))
</script>

<template>
  <el-card class="issues">
    <h2>异常与系统组件</h2>
    <el-collapse>
      <el-collapse-item v-if="overview" :title="'异常资源 · 节点 ' + nodes.length + ' / Pod ' + overview.cluster.abnormal_pod_count + ' / 等待中的 PVC ' + (overview.pending_pvcs?.length ?? '未知')">
        <el-button v-for="item in nodes" :key="item.name" link type="danger" @click="emit('node', item.name)">{{ item.name }} · NotReady</el-button>
        <p v-for="item in overview.pending_pvcs" :key="item.namespace + '/' + item.name">PVC Pending · {{ item.namespace }}/{{ item.name }}</p>
        <MonitoringPods v-if="overview.abnormal_pods.length" admin :pods="overview.abnormal_pods" />
        <p v-else>当前未发现异常 Pod</p>
      </el-collapse-item>
      <el-collapse-item :title="'系统组件 · ' + (components ? (unhealthy ?? '未知') + ' 个异常或未确认' : '暂无数据')">
        <p>状态采集 · {{ collectedAt(components?.collected_at) }} · {{ sourceStatus(components?.status) }}</p>
        <p v-for="message in components?.warnings" :key="message">{{ message }}</p>
        <details v-for="row in components?.data" :key="row.name">
          <summary>
            <el-tag size="small" :type="row.healthy === null ? 'info' : row.healthy ? 'success' : 'warning'">{{ row.healthy === null ? '未发现' : row.healthy ? '正常' : '异常' }}</el-tag>
            {{ row.name }} · {{ row.pods.length }} 个 Pod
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
      <el-collapse-item :title="'Prometheus 采集目标 · ' + (targets?.data ? targets.data.down + ' DOWN / ' + targets.data.total + ' 个目标' : '暂无数据')">
        <p>{{ sourceStatus(targets?.status) }} · {{ collectedAt(targets?.collected_at) }}</p>
        <p v-for="message in targets?.warnings" :key="message">{{ message }}</p>
        <el-table :data="targets?.data?.items || []" empty-text="暂无数据" max-height="380" size="small">
          <el-table-column prop="job" label="Job" min-width="155" />
          <el-table-column prop="instance" label="Instance" min-width="160" />
          <el-table-column label="健康" width="90"><template #default="{row}"><el-tag :type="row.health === 'up' ? 'success' : 'danger'">{{ row.health }}</el-tag></template></el-table-column>
          <el-table-column label="最后采集" min-width="155"><template #default="{row}">{{ collectedAt(row.last_scrape) }}</template></el-table-column>
          <el-table-column prop="last_error" label="最近错误" min-width="180" />
        </el-table>
      </el-collapse-item>
    </el-collapse>
    <el-drawer :model-value="Boolean(selected)" :title="selected?.name" @close="selected = null" size="min(94%, 920px)" destroy-on-close>
      <MonitoringEvidence v-if="selected" :key="selected.name" :target="selected" />
    </el-drawer>
  </el-card>
</template>
<style scoped>
.issues { margin-top: 16px; }
h2 { font-size: 15px; margin: 2px 0 14px; }
details { padding: 10px; border-bottom: 1px solid var(--border); overflow-wrap: anywhere; }
summary { cursor: pointer; font-weight: 600; }
.el-tag { margin-right: 8px; }
.component-pod { padding: 8px; background: var(--surface-muted); margin-top: 6px; }
.component-pod div, p { color: var(--text-secondary); font-size: 12px; }
</style>
