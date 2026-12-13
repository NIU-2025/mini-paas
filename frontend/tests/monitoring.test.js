import test from 'node:test'
import assert from 'node:assert/strict'
import { formatCpu, formatMemory, formatPercent, chartValue, sourceStatus } from '../src/utils/monitoring.js'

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
