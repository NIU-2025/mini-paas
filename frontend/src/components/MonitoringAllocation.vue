<script setup>
import { computed } from 'vue'
import { formatCpu, formatMemory, formatPercent } from '../utils/monitoring'

const props = defineProps({ resource: { type: Object, required: true }, name: String })
const cards = computed(() => [
  { key: 'cpu', label: 'CPU', unit: 'millicores', format: formatCpu, color: 'var(--primary)' },
  { key: 'memory', label: '内存', unit: 'bytes', format: formatMemory, color: 'var(--chart-teal)' }
].map(({ key, label, unit, format, color }) => {
  const value = field => format(props.resource[[key, field, unit].join('_')])
  return { label, color, capacity: value('capacity'), allocatable: value('allocatable'),
    requested: value('requests'), percent: props.resource[key + '_requests_percent'] }
}))
</script>

<template>
  <section>
    <header class="monitor-header">
      <h2 class="section-title">资源申请与调度</h2>
      <span class="monitor-note">{{ name || '整个集群' }} · 申请率为 Pod 已申请资源占可分配资源的比例</span>
    </header>
    <div class="monitor-grid-cards">
      <article v-for="card in cards" :key="card.label" class="monitor-panel">
        <div class="monitor-header">
          <b>{{ card.label }} 资源申请</b>
          <strong :class="{ exceeded: card.percent > 100 }">{{ Number.isFinite(card.percent) ? formatPercent(card.percent) : '暂无指标' }}</strong>
        </div>
        <el-progress v-if="Number.isFinite(card.percent)" :percentage="Math.min(100, Math.max(0, card.percent))"
                     :stroke-width="8" :show-text="false" :color="card.percent > 100 ? 'var(--danger)' : card.color" />
        <div class="values">
          <span>已申请 <b>{{ card.requested }}</b></span>
          <span>可分配 <b>{{ card.allocatable }}</b></span>
          <span>总容量 <b>{{ card.capacity }}</b></span>
        </div>
      </article>
    </div>
    <p v-if="resource.requests_estimated">部分 Pod 的资源申请量为估算值。</p>
  </section>
</template>

<style scoped>
.monitor-grid-cards { margin-top: 14px; }
strong { font-size: 19px; }
.el-progress { margin-block: 16px; }
.values { display: flex; flex-wrap: wrap; gap: 10px; justify-content: space-between; font-size: 12px; color: var(--text-secondary); }
.values b { color: var(--text-primary); font-size: 13px; font-weight: 550; }
.exceeded { color: var(--danger); }
p { color: var(--warning); font-size: 12px; }
</style>
