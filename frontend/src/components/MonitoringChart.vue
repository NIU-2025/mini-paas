<script setup>
import { onMounted, onUnmounted, ref, watch } from 'vue'
import { init, use } from 'echarts/core'
import { LineChart } from 'echarts/charts'
import { GridComponent, TooltipComponent } from 'echarts/components'
import { CanvasRenderer } from 'echarts/renderers'
import { chartValue } from '../utils/monitoring'

use([LineChart, GridComponent, TooltipComponent, CanvasRenderer])
const props = defineProps({ times: Array, lines: Array, unit: String })
const element = ref(null)
let chart, observer
function render() {
  if (!chart) return
  chart.setOption({
    animation: false,
    color: ['#366de0', '#0e9981'],
    grid: { left: 10, top: 14, bottom: 6, right: 16, containLabel: true },
    tooltip: { trigger: 'axis', confine: true, valueFormatter: value => chartValue(value, props.unit) },
    xAxis: {
      type: 'category', boundaryGap: false,
      data: props.times.map(t => new Date(t * 1000).toLocaleString('zh-CN', { month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', hour12: false })),
      axisTick: { show: false }, axisLine: { lineStyle: { color: '#dce4ed' } },
      axisLabel: { color: '#708097', hideOverlap: true, fontSize: 10, formatter: label => props.times.length <= 181 ? label.slice(-5) : label }
    },
    yAxis: {
      type: 'value', min: 0, splitNumber: 3, splitLine: { lineStyle: { color: '#edf1f6' } },
      axisLabel: { color: '#708097', fontSize: 10, formatter: value => chartValue(value, props.unit) }
    },
    series: props.lines.map(line => ({
      type: 'line', name: line.title, data: line.values, connectNulls: false,
      showSymbol: line.values.filter(Number.isFinite).length < 10, symbolSize: 4,
      lineStyle: { width: 2 }, areaStyle: { opacity: 0.055 }
    }))
  }, true)
}
onMounted(() => {
  chart = init(element.value)
  observer = new ResizeObserver(() => chart?.resize())
  observer.observe(element.value)
  render()
})
watch(() => [props.times, props.lines], render)
onUnmounted(() => { observer?.disconnect(); chart?.dispose(); chart = null })
</script>

<template><div ref="element" class="chart" /></template>
<style scoped>.chart { width: 100%; height: 176px; }</style>
