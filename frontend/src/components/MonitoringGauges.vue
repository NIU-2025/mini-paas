<script setup>
import { computed } from 'vue'
import { formatPercent, sampleTime, usageLabel } from '../utils/monitoring'

const props = defineProps({ samples: Object, capacity: Object, name: String, loading: Boolean })
const gauges = computed(() => [
  { id: 'cpu', title: 'CPU 使用率', color: 'var(--primary)', total: props.capacity?.cpu_capacity_millicores, divisor: 1000, unit: 'Core' },
  { id: 'memory', title: '内存使用率', color: 'var(--chart-teal)', total: props.capacity?.memory_capacity_bytes, divisor: 1024 ** 3, unit: 'GiB' },
  { id: 'disk', title: '根分区使用率', color: 'var(--chart-purple)' }
].map(item => {
  const sample = props.samples[item.id]
  const label = item.id === 'disk' ? (props.name || '整个集群') + ' · /' :
    usageLabel(sample?.value, item.total, item.divisor, item.unit)
  return { ...item, label, sample }
}))
</script>

<template>
  <div>
    <div class="gauges">
      <article v-for="item in gauges" :key="item.id" class="monitor-panel">
        <el-progress v-if="item.sample" type="circle" :percentage="Math.max(0, Math.min(100, item.sample.value))"
                     :width="108" :stroke-width="9" :color="item.color" :aria-label="item.title">
          <strong>{{ formatPercent(item.sample.value) }}</strong>
        </el-progress>
        <div v-else class="blank">{{ loading ? '加载中' : '暂无指标' }}</div>
        <div>
          <h3>{{ item.title }}</h3>
          <b>{{ item.label }}</b>
          <small v-if="item.sample" :class="{ delayed: item.sample.delayed || Date.now() / 1000 - item.sample.time > 120 }">
            {{ sampleTime(item.sample) }}
          </small>
        </div>
      </article>
    </div>
    <div class="monitor-note">使用率取自 Prometheus Node Exporter 的最近有效采样。CPU、内存用量按该比例与 Kubernetes 总容量估算。</div>
  </div>
</template>

<style scoped>
.gauges { display: grid; gap: var(--panel-gap); grid-template-columns: repeat(3, minmax(0,1fr)); }
article { display: flex; align-items: center; gap: clamp(14px, 1.6vw, 28px); font-variant-numeric: tabular-nums; overflow-wrap: anywhere; }
article > :first-child { flex: none; }
.blank { display: grid; place-items: center; width: 108px; height: 108px; border-radius: 50%; border: 9px solid #eaf0f7; color: var(--text-secondary); font-size: 13px; }
strong { color: var(--text-primary); font-size: 21px; font-weight: 650; letter-spacing: -.04em; }
h3 { font-size: 15px; margin: 0 0 9px; }
b { font-size: 14px; font-weight: 550; }
small { display: block; color: var(--text-secondary); margin-top: 8px; font-size: 12px; }
.delayed { color: var(--warning); }
.monitor-note { margin-top: 10px; }
@container (max-width: 960px) {
  article { flex-direction: column; text-align: center; padding: 16px; gap: 10px; }
}
@container (max-width: 600px) {
  .gauges { grid-template-columns: 1fr; }
  article { flex-direction: row; text-align: left; gap: 20px; }
}
</style>
