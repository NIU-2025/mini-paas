import test from 'node:test'
import assert from 'node:assert/strict'
import { formatRunTime, formatSeconds, runSequence, runStatus, traceCost, traceName, traceType } from '../src/utils/agent-monitoring.js'

test('trace names and types use Chinese fallbacks', () => {
  assert.deepEqual(['agent_run', 'load_context', 'model_call', 'tool_dispatch', 'other'].map(traceName),
    ['助手执行流程', '整理对话信息', '大模型生成回答', '查询平台数据', '其他处理步骤'])
  assert.deepEqual(['GENERATION', 'SPAN', 'other'].map(traceType), ['模型调用', '执行步骤', '其他类型'])
})

test('run statuses and visible sequences are readable', () => {
  assert.deepEqual(['queued', 'running', 'succeeded', 'failed', 'cancelled', 'interrupted', 'other'].map(runStatus),
    ['排队中', '运行中', '已成功', '失败', '已取消', '已中断', '未知状态'])
  assert.deepEqual(['preparing_approval', 'awaiting_approval', 'resume_pending'].map(runStatus),
    ['准备审批', '等待确认', '等待恢复'])
  assert.deepEqual([0, 1].map(runSequence), ['第 1 次', '第 2 次'])
})

test('durations and UTC timestamps are formatted safely', () => {
  assert.equal(formatSeconds(4.597), '4.597 秒')
  assert.equal(formatSeconds(0.067), '0.067 秒')
  assert.equal(formatSeconds(null), '-')
  assert.equal(formatSeconds('invalid'), '-')
  assert.equal(formatRunTime('2026-12-11T07:32:42'), '2026-12-11 15:32:42')
  assert.equal(formatRunTime('2026-12-11T07:32:42Z'), '2026-12-11 15:32:42')
  assert.equal(formatRunTime('invalid'), '-')
})

test('only known generation costs are converted', () => {
  const formatCost = amount => `¥${Number(amount) * 6.67}`
  assert.equal(traceCost({ type: 'SPAN', totalCost: null }, formatCost), '-')
  assert.equal(traceCost({ type: 'GENERATION', totalCost: null }, formatCost), '暂不可用')
  assert.equal(traceCost({ type: 'GENERATION', totalCost: 1 }, formatCost), '¥6.67')
  assert.equal(traceCost({ type: 'other', totalCost: 1 }, formatCost), '-')
})
