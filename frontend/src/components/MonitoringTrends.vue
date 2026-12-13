<script setup>
import { computed, defineAsyncComponent, ref } from 'vue'
import { getTrend } from '../api/monitoring'
import { useSelection } from '../composables/useMonitoring'
import { chartValue, collectedAt, sourceStatus } from '../utils/monitoring'

const MonitoringChart = defineAsyncComponent(() => import('./MonitoringChart.vue'))
const props = defineProps({ scope: { type: String, required: true }, name: String })
const range = ref('1h')
const { result, loading, failed, refresh } = useSelection(
  () => [props.scope, props.name, range.value],
  ([scope, name, period], signal) => getTrend(scope, name, period, signal)
)
defineExpose({ refresh })
const titles = { cpu: 'CPU', memory: '内存', disk: '根分区', read: '读取', write: '写入', receive: '接收', transmit: '发送', throttling: 'CPU 限流', restarts: '累计重启' }
const cards = computed(() => {
  const series = result.value?.data?.series || {}
  const host = ['node', 'cluster'].includes(props.scope)
  const groups = [['CPU 使用' + (host ? '率' : '量'), 'cpu'], ['内存使用' + (host ? '率' : '量'), 'memory']]
  if (host) groups.push(['根分区使用率', 'disk'], ['磁盘读写', 'read', 'write'], ['网络流量', 'receive', 'transmit'])
  if (props.scope === 'pod') groups.push(['CPU 限流比例', 'throttling'], ['容器累计重启', 'restarts'])
  return groups.map(([title, ...keys]) => {
    const lines = keys.filter(key => series[key]).map(key => ({ ...series[key], title: titles[key] }))
    return { title, lines, available: lines.some(line => line.values.some(Number.isFinite)) }
  })
})
</script>

<template>
  <section class="trends">
    <header>
      <div>
        <h2>资源趋势</h2>
        <small>Prometheus · 采集间隔 1 分钟
          <template v-if="result"> · {{ sourceStatus(result.status) }} · {{ collectedAt(result.collected_at) }}</template>
        </small>
      </div>
      <div class="controls">
        <el-radio-group v-model="range" size="small" aria-label="历史时间范围">
          <el-radio-button v-for="key in ['1h','6h','24h','7d']" :key="key" :value="key">{{ key }}</el-radio-button>
        </el-radio-group>
        <el-button text size="small" :loading="loading" @click="refresh">刷新趋势</el-button>
      </div>
    </header>
    <el-skeleton v-if="loading" :rows="3" animated />
    <el-alert v-else-if="failed" type="warning" title="趋势查询失败，其他监控数据仍可查看" :closable="false" />
    <template v-else-if="result">
      <p v-for="message in result.warnings" :key="message">{{ message }}</p>
      <div v-if="result.data" class="trend-grid">
        <article v-for="card in cards" :key="card.title">
          <header>
            <strong>{{ card.title }}</strong>
            <div class="legend">
              <span v-for="line in card.lines" :key="line.title">
                {{ card.lines.length > 1 ? line.title : '末值' }} {{ chartValue(line.values.at(-1), line.unit) }}
              </span>
            </div>
          </header>
          <MonitoringChart v-if="card.available" :times="result.data.timestamps" :lines="card.lines" :unit="card.lines[0].unit" />
          <div v-else class="missing">暂无数据</div>
        </article>
      </div>
    </template>
  </section>
</template>

<style scoped>
.trends { margin: 16px 0; border: 1px solid var(--border); background: white; border-radius: 10px; padding: 18px; }
header, .controls, .legend { display: flex; align-items: center; flex-wrap: wrap; gap: 8px; }
header { justify-content: space-between; }
h2 { font-size: 15px; margin: 0 0 6px; }
small, .missing { color: var(--text-secondary); font-size: 12px; }
p { color: #98631e; font-size: 12px; }
.trend-grid { margin-top: 16px; display: grid; grid-template-columns: repeat(auto-fit,minmax(min(330px,100%),1fr)); gap: 12px; }
article { min-width: 0; padding: 14px 8px 6px; border-radius: 8px; border: 1px solid #e7edf5; }
article header { padding: 0 8px; font-size: 13px; }
.legend { color: #366de0; font-size: 12px; font-variant-numeric: tabular-nums; }
.legend span + span { color: #0e8974; }
.missing { display: grid; place-items: center; height: 176px; }
</style>
