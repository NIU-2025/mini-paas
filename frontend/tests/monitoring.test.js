import test from 'node:test'
import assert from 'node:assert/strict'
import { effectScope, nextTick, ref } from 'vue'
import { useSelection } from '../src/composables/useMonitoring.js'
import { formatCpu, formatMemory, formatPercent, chartValue, sourceStatus, trendSourceStatus, combinedStatus, latestSample, runningByNode, usageLabel } from '../src/utils/monitoring.js'

test('empty trends distinguish a healthy query from an unqueried workspace and errors', () => {
  const empty = { status: 'no_data', data: { series: {} } }
  assert.equal(sourceStatus(trendSourceStatus(empty, false)), '正常')
  assert.equal(trendSourceStatus({ status: 'no_data', data: null }, false), undefined)
  assert.equal(trendSourceStatus(empty, true), 'unavailable')
  assert.equal(trendSourceStatus({ status: 'unavailable' }, false), 'unavailable')
  assert.equal(trendSourceStatus({ status: 'partial' }, false), 'partial')
})

test('trend refresh keeps samples on failure but clears them on a successful empty query', async () => {
  const scope = effectScope()
  let response = { status: 'available', point_count: 1 }
  const selection = scope.run(() => useSelection(() => '1h', async () => ({ data: response }), { retain: true }))
  await nextTick()
  response = { status: 'unavailable', point_count: 0 }
  selection.refresh()
  await nextTick()
  assert.equal(selection.failed.value, true)
  assert.equal(selection.result.value.point_count, 1)
  response = { status: 'no_data', point_count: 0 }
  selection.refresh()
  await nextTick()
  assert.equal(selection.failed.value, false)
  assert.equal(selection.result.value.point_count, 0)
  scope.stop()
})

test('gauges keep zero, timestamps and gaps separate', () => {
  assert.deepEqual(latestSample([100, 160, 220], [25, 0, null]), { time: 160, value: 0, delayed: true })
  assert.equal(latestSample([100, 160], [NaN, null]), null)
  assert.equal(usageLabel(67.5, 8000, 1000, 'Core'), '约 5.40 / 8 Core')
  assert.equal(usageLabel(null, 8000, 1000, 'Core'), '容量 8 Core')
  assert.equal(combinedStatus(['unavailable', 'available']), 'partial')
})

test('running count includes unready running Pods but excludes scheduled pending Pods', () => {
  const counts = runningByNode({ nodes: [{ name: 'a', pod_count: 4 }],
    abnormal_pods: ['Pending', 'Running', 'Failed', 'Unknown'].map(phase => ({ node_name: 'a', phase })) })
  assert.equal(counts.get('a'), 2)
})

test('switching scopes cancels old responses, refresh failure retains only the current scope', async () => {
  const scope = effectScope(), node = ref('first'), calls = []
  const selection = scope.run(() => useSelection(() => [node.value, '1h'], (key, signal) =>
    new Promise((resolve, reject) => calls.push({ key, signal, resolve, reject })), { retain: true }))
  node.value = 'second'
  await nextTick()
  assert.equal(calls[0].signal.aborted, true)
  calls[1].resolve({ data: 'second' })
  calls[0].resolve({ data: 'first' })
  await nextTick()
  assert.equal(selection.result.value, 'second')
  selection.refresh()
  await nextTick()
  calls[2].reject(new Error('offline'))
  await nextTick()
  assert.equal(selection.failed.value, true)
  assert.equal(selection.result.value, 'second')
  node.value = 'third'
  await nextTick()
  assert.equal(selection.result.value, null)
  scope.stop()
  assert.equal(calls[3].signal.aborted, true)
})

test('trend values distinguish missing samples, real zeroes and rates', () => {
  assert.equal(chartValue(null, 'm'), '暂无数据')
  assert.equal(chartValue(0, 'm'), '0 m')
  assert.equal(chartValue(1048576, 'B/s'), '1.00 MiB/s')
  assert.equal(sourceStatus('partial'), '部分可用')
})

test('missing metrics are not displayed as zero', () => {
  for (const value of [null, undefined, '']) {
    assert.equal(formatCpu(value), '暂无指标')
    assert.equal(formatMemory(value), '暂无指标')
    assert.equal(formatPercent(value), '--')
  }
})
test('units and percentages preserve overcommit', () => {
  assert.equal(formatCpu(1000), '1 Core')
  assert.equal(formatCpu(8), '8m')
  assert.equal(formatMemory(1073741824), '1.00 GiB')
  assert.equal(formatPercent(120.4), '120.4%')
})
