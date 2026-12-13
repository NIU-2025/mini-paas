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
  const style = getComputedStyle(element.value)
  const time = new Intl.DateTimeFormat('zh-CN', { month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', second: '2-digit', hour12: false })
  chart.setOption({
    animation: false,
    color: props.lines.map(line => style.getPropertyValue(line.color).trim()),
    textStyle: { fontFamily: style.fontFamily, color: style.getPropertyValue('--text-secondary') },
    grid: { left: 6, top: 18, bottom: 8, right: 12, outerBoundsMode: 'same', outerBoundsContain: 'axisLabel' },
    tooltip: {
      trigger: 'axis', confine: true, borderWidth: 0, backgroundColor: '#172742',
      textStyle: { color: '#fff', fontSize: 12 }, axisPointer: { lineStyle: { color: '#a2b3cf', type: 'dashed' } },
      valueFormatter: value => chartValue(value, props.unit)
    },
    xAxis: {
      type: 'category', boundaryGap: false,
      data: props.times.map(t => time.format(t * 1000)),
      axisTick: { show: false }, axisLine: { lineStyle: { color: '#dce4ed' } },
      axisLabel: { color: '#708097', hideOverlap: true, fontSize: 11, formatter: label => props.times.at(-1) - props.times[0] <= 21600 ? label.slice(-8,-3) : label.slice(0,-3) }
    },
    yAxis: {
      type: 'value', min: 0, splitNumber: 3, splitLine: { lineStyle: { color: '#e5ebf4', type: 'dashed' } },
      axisLabel: { color: '#708097', fontSize: 11, formatter: value => chartValue(value, props.unit) }
    },
    series: props.lines.map(line => ({
      type: 'line', name: line.title, data: line.values || [], connectNulls: false,
      showSymbol: (line.values || []).filter(Number.isFinite).length < 10, symbolSize: 4,
      lineStyle: { width: 2 }, areaStyle: { opacity: 0.09 }
    }))
  }, true)
}
onMounted(() => {
  observer = new ResizeObserver(() => {
    if (!element.value?.clientWidth || !element.value.clientHeight) return
    if (chart) chart.resize()
    else {
      chart = init(element.value)
      render()
    }
  })
  observer.observe(element.value)
})
watch(() => [props.times, props.lines], render)
onUnmounted(() => { observer?.disconnect(); chart?.dispose(); chart = null })
</script>

<template><div ref="element" class="chart" /></template>
<style scoped>.chart { width: 100%; height: var(--chart-height, 176px); }</style>
