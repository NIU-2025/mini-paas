<script setup>
import { computed, defineAsyncComponent, ref, watch } from 'vue'
import { getTrend } from '../api/monitoring'
import { useSelection } from '../composables/useMonitoring'
import { chartValue, collectedAt, formatPercent, latestSample, sampleTime, sourceStatus, trendSourceStatus } from '../utils/monitoring'

const MonitoringChart = defineAsyncComponent(() => import('./MonitoringChart.vue'))
const props = defineProps({ scope: { type: String, required: true }, name: String })
const emit = defineEmits(['status'])
const ranges = { '1h': '1 小时', '6h': '6 小时', '24h': '24 小时', '7d': '7 天' }
const range = ref('1h')
const host = computed(() => ['node', 'cluster'].includes(props.scope))
const { result, loading, failed, refresh } = useSelection(
  () => [props.scope, props.name, range.value],
  ([scope, name, period], signal) => getTrend(scope, name, period, signal),
  { retain: true, interval: host.value ? 180000 : 0 }
)
defineExpose({ refresh, loading })
const status = computed(() => trendSourceStatus(result.value, failed.value))
watch(status, value => emit('status', value), { immediate: true })
const statusLabel = computed(() => {
  if (failed.value) return '查询失败'
  if (loading.value && !result.value) return '正在查询'
  if (!status.value && result.value?.status === 'no_data') return '暂无实例'
  return sourceStatus(status.value)
})
function emptyLabel(lines) {
  if (status.value === 'unavailable' || lines.some(line => line.status === 'unavailable')) return '指标查询失败'
  if (!status.value && result.value?.status === 'no_data') return '暂无实例'
  return '当前时间范围内暂无数据'
}

const titles = { cpu: 'CPU', memory: '内存', disk: '根分区', read: '读取', write: '写入', receive: '接收', transmit: '发送', throttling: 'CPU 限流', restarts: '累计重启' }
const colors = { cpu: '--primary', memory: '--chart-teal', disk: '--chart-purple', write: '--chart-teal', transmit: '--chart-teal' }
const samples = computed(() => {
  const data = result.value?.data
  return Object.fromEntries(Object.entries(data?.series || {}).map(([key, line]) => [key, latestSample(data.timestamps, line.values)]))
})
const cards = computed(() => {
  const series = result.value?.data?.series || {}
  const groups = [['CPU 使用' + (host.value ? '率' : '量'), 'cpu'], ['内存使用' + (host.value ? '率' : '量'), 'memory']]
  if (host.value) groups.push(['根分区使用率', 'disk'], ['磁盘读写速率', 'read', 'write'], ['网络流量', 'receive', 'transmit'])
  if (props.scope === 'pod') groups.push(['CPU 限流比例', 'throttling'], ['容器累计重启', 'restarts'])
  return groups.map(([title, ...keys]) => {
    const lines = keys.map(key => ({
      ...series[key], title: titles[key], sample: samples.value[key], color: colors[key] || '--primary'
    }))
    return { title, lines, unit: lines.find(line => line.unit)?.unit, available: lines.some(line => line.sample) }
  })
})
</script>

<template>
  <section class="trends">
    <header class="monitor-header">
      <slot name="controls">
        <div>
          <h2 class="section-title">资源趋势</h2>
          <span class="monitor-note">Prometheus · {{ statusLabel }}<template v-if="result?.collected_at"> · {{ collectedAt(result.collected_at) }}</template></span>
        </div>
      </slot>
      <div class="controls">
        <el-radio-group v-model="range" aria-label="历史时间范围">
          <el-radio-button v-for="(label, key) in ranges" :key="key" :value="key">{{ label }}</el-radio-button>
        </el-radio-group>
        <el-button v-if="!host" text size="small" :loading="loading" @click="refresh">刷新趋势</el-button>
      </div>
    </header>
    <el-alert v-if="failed" type="warning" :title="result?.point_count ? '刷新失败，保留上次成功的趋势与采样值' : '趋势查询失败，请稍后重试'" :closable="false" />
    <el-alert v-else-if="result?.warnings?.length" :type="result.status === 'no_data' ? 'info' : 'warning'"
              :title="result.warnings.join('。')" :closable="false" />
    <slot name="summary" :samples="samples" :loading="loading && !result" />
    <div v-if="host" class="monitor-header">
      <h2 class="section-title">资源趋势</h2>
      <span class="monitor-note">Prometheus · {{ name || '整个集群' }} · {{ statusLabel }}<template v-if="result?.collected_at"> · 查询截至 {{ collectedAt(result.collected_at) }}</template></span>
    </div>
    <div class="trend-grid" :class="{ host }" :aria-busy="loading">
      <article v-for="(card, i) in cards" :key="card.title" class="monitor-panel" :class="{ main: i < 2 }">
        <header class="monitor-header">
          <strong>{{ card.title }}</strong>
          <div v-if="card.available" class="legend">
            <span v-for="line in card.lines" :key="line.title" :style="{ '--line': 'var(' + line.color + ')' }"
                  :title="line.sample ? sampleTime(line.sample) : emptyLabel([line])">
              {{ card.lines.length > 1 ? line.title : '' }}
              <b v-if="line.sample">{{ host && line.unit === '%' ? formatPercent(line.sample.value) : chartValue(line.sample.value, line.unit) }}</b>
              <b v-else>{{ emptyLabel([line]) }}</b>
              <small v-if="line.sample?.delayed">延迟</small>
            </span>
          </div>
        </header>
        <MonitoringChart v-if="card.available" :times="result.data.timestamps" :lines="card.lines" :unit="card.unit" />
        <div v-else class="missing"><el-skeleton v-if="loading" :rows="3" animated /><span v-else>{{ emptyLabel(card.lines) }}</span></div>
      </article>
    </div>
  </section>
</template>

<style scoped>
.trends { display: grid; gap: var(--panel-gap); min-width: 0; margin-block: var(--section-gap); }
.controls, .legend { display: flex; align-items: center; flex-wrap: wrap; gap: 8px; }
.controls :deep(.el-radio-button__inner) { padding: 8px 13px; font-weight: 500; }
.trend-grid { display: grid; grid-template-columns: repeat(6,minmax(0,1fr)); gap: var(--panel-gap); }
article { grid-column: span 3; --chart-height: 205px; padding: 16px 12px 10px; }
.host article:not(.main) { grid-column: span 2; --chart-height: 158px; }
article header { margin: 0 6px 6px; font-size: 14px; gap: 8px; }
.legend { font-size: 12px; color: var(--text-secondary); font-variant-numeric: tabular-nums; }
.legend span { display: inline-flex; align-items: center; gap: 5px; }
.legend span::before { content: ''; width: 9px; height: 3px; border-radius: 2px; background: var(--line); }
.legend b { color: var(--text-primary); font-weight: 600; }
.main .legend b { font-size: 16px; }
.legend small { color: var(--warning); }
.missing { display: grid; place-items: center; height: var(--chart-height); color: var(--text-secondary); font-size: 13px; }
@container (max-width: 980px) {
  .host article:not(.main) { grid-column: span 3; }
  .host article:last-child { grid-column: span 6; }
}
@media (max-width: 820px) {
  article, .host article:not(.main) { grid-column: span 6; --chart-height: 175px; }
  .controls :deep(.el-radio-button__inner) { padding-inline: 9px; }
}
</style>
