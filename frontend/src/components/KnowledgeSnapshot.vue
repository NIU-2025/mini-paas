<script setup>
import { computed, onMounted, onUnmounted, ref } from 'vue'
import { reportSnapshot } from '../api/knowledge'
import { message, snapshotMetrics, snapshotValue } from '../utils/knowledge'
import { formatRunTime } from '../utils/agent-monitoring'

const props = defineProps({ id: { type: Number, required: true } })
const emit = defineEmits(['close'])
const data = ref(null), error = ref(''), loading = ref(false)
let controller
const names = {
  cpu: 'CPU 使用量', memory: '内存使用量', disk: '根分区使用率', read: '磁盘读取', write: '磁盘写入',
  receive: '网络接收', transmit: '网络发送', throttling: 'CPU 限流率', not_ready: '未就绪节点',
  restart_rate: '容器重启速率', restarts: '容器重启次数',
}
const states = { available: '完整', partial: '部分覆盖', no_data: '暂无数据', unavailable: '不可用' }
const basic = { 'instances.stock': '实例总数', 'instances.desired_running': '期望运行实例', 'restarts.increase': '重启增量' }
const platform = {
  'users.stock': '用户总数', 'nodes.total': '节点总数', 'nodes.ready': '就绪节点',
  'pods.total': 'Pod 总数', 'pods.abnormal': '异常 Pod', 'components.pods': '组件 Pod',
  'components.not_ready': '未就绪组件 Pod',
}
const resources = computed(() => data.value.scope_type === 'platform' ? { ...basic, ...platform } : basic)
const metrics = computed(() => snapshotMetrics(data.value.metrics_data?.metrics))
const point = computed(() => data.value.metrics_data?.point ?? {})
const instances = computed(() => Object.entries(data.value.metrics_data?.instances ?? {}).map(([id, name]) => ({ id, name })))
const quotas = [{ key: 'cpu', label: 'CPU (m)' }, { key: 'memory', label: '内存 (MiB)' }, { key: 'storage', label: '存储 (GiB)' }]
const columns = { total: '总配额', allocated: '已分配', remaining: '剩余' }
function metricName(key) {
  if (data.value.scope_type === 'platform' && ['cpu', 'memory'].includes(key)) return key === 'cpu' ? 'CPU 使用率' : '内存使用率'
  return names[key] || key
}
async function load() {
  controller?.abort()
  const request = controller = new AbortController()
  loading.value = true
  try { data.value = (await reportSnapshot(props.id, request.signal)).data; error.value = '' }
  catch (e) { if (!request.signal.aborted) error.value = message(e) }
  finally { if (!request.signal.aborted) loading.value = false }
}
onMounted(load)
onUnmounted(() => controller?.abort())
</script>

<template>
  <el-drawer :model-value="true" append-to-body size="min(96vw, 900px)" title="每日快照" @closed="emit('close')">
    <el-alert v-if="error" type="error" :title="data ? error + '，显示上次获取的快照' : error" :closable="false"><el-button text :loading="loading" @click="load">重试</el-button></el-alert>
    <el-skeleton v-if="loading && !data" animated :rows="6" />
    <template v-if="data">
      <div class="snapshot-heading"><div><strong>采集概览</strong><p>展示选定日期的采集数据与覆盖情况。</p></div><el-button text :loading="loading" @click="load">刷新</el-button></div>
      <el-descriptions :column="2" border>
        <el-descriptions-item label="统计日期">{{ data.snapshot_date || '—' }}</el-descriptions-item>
        <el-descriptions-item label="统计范围">{{ data.scope_type === 'platform' ? '平台' : '用户 ' + data.scope_id }}</el-descriptions-item>
        <el-descriptions-item label="采集状态">{{ states[data.status] || '—' }}</el-descriptions-item>
        <el-descriptions-item label="采集时间">{{ data.collected_at ? formatRunTime(data.collected_at) : '—' }}</el-descriptions-item>
        <el-descriptions-item label="数据质量" :span="2">
          {{ states[data.data_quality?.status] || '—' }}
          <span v-if="data.data_quality?.missing?.length"> · 采集不完整的指标包括 {{ data.data_quality.missing.map(metricName).join('、') }}</span>
        </el-descriptions-item>
      </el-descriptions>
      <el-alert v-if="data.data_quality?.historical_backfill" type="info" :closable="false"
        title="此快照为历史补采，部分当时的资源和配额信息无法还原。" />
      <h3>指标数据</h3>
      <el-table :data="metrics" empty-text="暂无指标数据">
        <el-table-column label="指标" min-width="150"><template #default="{ row }">{{ metricName(row.key) }} {{ row.unit }}</template></el-table-column>
        <el-table-column v-for="(title, key) in { average: '日均值', min: '最小值', max: '最大值', count: '样本数' }"
          :key="key" :label="title" align="right" min-width="94">
          <template #default="{ row }">{{ snapshotValue(row[key]) }}</template>
        </el-table-column>
        <el-table-column prop="coverageText" label="覆盖率" align="right" min-width="102" />
        <el-table-column label="状态" min-width="95"><template #default="{ row }">{{ states[row.status] || '—' }}</template></el-table-column>
      </el-table>
      <h3>资源信息</h3>
      <el-descriptions :column="2" border>
        <el-descriptions-item v-for="(label, key) in resources" :key="key" :label="label">{{ snapshotValue(point[key]) }}</el-descriptions-item>
      </el-descriptions>
      <h3>资源配额</h3>
      <el-table :data="quotas">
        <el-table-column label="资源" prop="label" />
        <el-table-column v-for="(title, key) in columns" :key="key" :label="title" align="right">
          <template #default="{ row }">{{ snapshotValue(point['quota.' + row.key + '.' + key]) }}</template>
        </el-table-column>
        <el-table-column label="预留量" align="right"><template #default="{ row }">{{ snapshotValue(point['reserved.' + row.key]) }}</template></el-table-column>
      </el-table>
      <template v-if="data.scope_type === 'user'">
        <h3>实例信息</h3>
        <el-table :data="instances" empty-text="暂无实例信息" max-height="300">
          <el-table-column prop="id" label="实例 ID" />
          <el-table-column label="实例名称"><template #default="{ row }">{{ row.name || '—' }}</template></el-table-column>
        </el-table>
      </template>
    </template>
  </el-drawer>
</template>

<style scoped>
h3 { font-size: 15px; margin: 24px 0 10px; }
.snapshot-heading { display:flex; align-items:flex-start; justify-content:space-between; gap:12px; margin:16px 0; }
.snapshot-heading p { color:var(--text-secondary); font-size:12px; margin:6px 0 0; }
.el-alert { margin-top: 12px; }
</style>
