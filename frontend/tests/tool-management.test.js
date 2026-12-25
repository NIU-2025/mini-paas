import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import {
  argumentEntries, auditCardKey, evidenceEntries, hasComplexArguments, operationTimeline,
  safeJson, schemaTypeLabel, toolParameterRows, toolsCardKey,
} from '../src/utils/toolManagement.js'

test('tool parameter rows explain types, required flags and defaults', () => {
  const schema = {
    type: 'object',
    required: ['namespace', 'name'],
    properties: {
      namespace: { type: 'string', description: '命名空间', minLength: 1 },
      name: { type: 'string', description: '控制器名称' },
      limit: { type: 'integer', description: '返回数量上限', default: 20, minimum: 1, maximum: 100 },
      mode: { type: 'string', enum: ['fast', 'full'], description: '查询模式' },
      selector: { anyOf: [{ type: 'object' }, { type: 'null' }] },
      tags: { type: 'array', items: { type: 'string' } },
    },
  }
  const result = toolParameterRows(schema)
  assert.equal(result.state, 'ready')
  assert.deepEqual(result.rows.map(row => row.name), ['namespace', 'name', 'limit', 'mode', 'selector', 'tags'])
  assert.deepEqual(result.rows.map(row => row.required), [true, true, false, false, false, false])
  assert.equal(result.rows[2].defaultValue, '20')
  assert.match(result.rows[2].constraints, /最小 1/)
  assert.match(result.rows[2].constraints, /最大 100/)
  assert.equal(result.rows[3].constraints, '可选值：fast / full')
  assert.equal(result.rows[4].type, '对象 / 字典')
  assert.equal(result.rows[4].complex, true)
  assert.equal(result.rows[5].type, '数组<字符串>')
  assert.equal(result.rows[0].defaultValue, '—')
  assert.equal(result.rows[0].complex, false)
})

test('tool parameters distinguish empty and unavailable schemas', () => {
  assert.deepEqual(toolParameterRows({ type: 'object', properties: {} }), { state: 'empty', rows: [] })
  assert.deepEqual(toolParameterRows(null), { state: 'unavailable', rows: [] })
  assert.deepEqual(toolParameterRows('bad'), { state: 'unavailable', rows: [] })
  assert.equal(toolParameterRows({ $ref: '#/$defs/Input' }).state, 'unavailable')
  assert.equal(schemaTypeLabel({ $ref: '#/$defs/Item' }, { $defs: { Item: { type: 'object', properties: { a: { type: 'string' } } } } }), '对象')
  assert.equal(schemaTypeLabel({ anyOf: [{ type: 'string' }, { type: 'integer' }] }, {}), '字符串 / 整数')
  assert.equal(schemaTypeLabel({ type: ['string', 'null'] }, {}), '字符串')
})

test('execution arguments use Chinese labels without inventing unknown meanings', () => {
  const entries = argumentEntries({ instance_id: 8, limit: 20, tail_lines: 50, ssh_enabled: false, name: '', extra_thing: 'x', actions: ['create', 'start'] })
  assert.deepEqual(entries.map(entry => entry.label), ['实例 ID', '返回数量', '日志行数', 'SSH', 'extra_thing', '操作序列'])
  assert.deepEqual(entries.map(entry => entry.value), ['8', '20', '50', '否', 'x', '创建、启动'])
  assert.deepEqual(argumentEntries(null), [])
  assert.equal(hasComplexArguments({ limit: 20 }), false)
  assert.equal(hasComplexArguments({ actions: ['create'] }), true)
})

test('operation timeline keeps only real timestamps and never relabels updated_at', () => {
  const timeline = operationTimeline({
    created_at: '2026-12-25T02:30:00',
    decision_at: '2026-12-25T02:30:05',
    approved_at: '2026-12-25T02:30:05',
    intent_committed_at: '2026-12-25T02:30:06',
    started_at: '2026-12-25T02:30:06',
    platform_status: { checked_at: '2026-12-25T02:31:10+00:00' },
    finished_at: '2026-12-25T02:31:20',
    updated_at: '2026-12-25T02:31:20',
    approval_status: 'approved',
  })
  assert.deepEqual(timeline.map(item => item.label), ['发起操作', '审批通过', '提交执行', '最近一次状态核验', '操作结束'])
  const rejected = operationTimeline({ created_at: '2026-12-25T02:30:00', decision_at: '2026-12-25T02:30:05', approval_status: 'rejected', updated_at: '2026-12-25T02:30:05' })
  assert.deepEqual(rejected.map(item => item.label), ['发起操作', '审批拒绝'])
  const onlyUpdated = operationTimeline({ created_at: '2026-12-25T02:30:00', updated_at: '2026-12-25T02:35:00' })
  assert.deepEqual(onlyUpdated.map(item => item.label), ['发起操作', '最近更新'])
  assert.deepEqual(operationTimeline({}), [])
  assert.deepEqual(operationTimeline(null), [])
})

test('verification evidence is readable and unknown keys stay in the folded block', () => {
  const { rows, unknown } = evidenceEntries({
    generation: 3, observed_generation: 3, desired: 2, ready: 2, actual_replicas: 1, available: 1,
    fields: { image: 'registry/app:v2', 'requests.cpu': '250m' },
    abnormal: [{ name: 'app-1', reason: 'CrashLoopBackOff' }],
    raw_debug: { nested: true },
  })
  const byKey = Object.fromEntries(rows.map(row => [row.key, row.value]))
  assert.equal(byKey.generation, '3')
  assert.equal(byKey.expected_generation, undefined)
  assert.match(byKey.fields, /镜像 = registry\/app:v2/)
  assert.match(byKey.fields, /CPU 申请 = 250m/)
  assert.equal(byKey.abnormal, 'app-1（CrashLoopBackOff）')
  assert.deepEqual(unknown, { raw_debug: { nested: true } })
  assert.equal(evidenceEntries(null).unknown, null)
  assert.deepEqual(evidenceEntries({ reason: 'x' }).rows, [{ key: 'reason', label: '失败原因', value: 'x' }])
})

test('overview card highlight follows exact filter state only', () => {
  const base = { search: '', risk: 'all', role: 'all', scope: 'all', visibility: 'all', availability: 'all' }
  assert.equal(toolsCardKey(base), 'all')
  assert.equal(toolsCardKey({ ...base, risk: 'readonly' }), 'readonly')
  assert.equal(toolsCardKey({ ...base, risk: 'write' }), 'write')
  assert.equal(toolsCardKey({ ...base, availability: 'enabled' }), 'enabled')
  assert.equal(toolsCardKey({ ...base, risk: 'write', role: 'admin' }), null)
  assert.equal(toolsCardKey({ ...base, availability: 'enabled', search: 'pod' }), null)
  assert.equal(toolsCardKey({ ...base, risk: 'readonly', availability: 'enabled' }), null)
  const clean = { tool_name: '', operation_id: '', status: '', authorization_status: '', user_id: null, page: 3 }
  assert.equal(auditCardKey('audit', clean), 'calls')
  assert.equal(auditCardKey('audit', { ...clean, tool_name: 'get_pod' }), null)
  assert.equal(auditCardKey('audit', { ...clean, user_id: 7 }), null)
  assert.equal(auditCardKey('tools', clean), null)
})

test('tool management view keeps required interactions and safe states', () => {
  const view = readFileSync(new URL('../src/views/admin/ToolManagementView.vue', import.meta.url), 'utf8')
  assert.match(view, /@click="selectCard\(card\.key\)"/)
  assert.match(view, /:aria-pressed="activeCard === card\.key \? 'true' : 'false'"/)
  assert.match(view, /toolsCardKey\(/)
  assert.match(view, /auditCardKey\(/)
  assert.match(view, /statsState\.value !== 'ready'/)
  assert.match(view, /统计加载中…/)
  assert.match(view, /统计暂不可用/)
  assert.match(view, /该工具无需输入参数。/)
  assert.match(view, /参数信息暂不可用/)
  assert.match(view, /查看该工具调用记录/)
  assert.match(view, /show-status="false" :show-target="false"/)
  assert.match(view, /操作详情加载失败，请重试。/)
  assert.match(view, /v-if="operationEvidence\.rows\.length"/)
  assert.match(view, /操作时间线/)
  assert.doesNotMatch(view, /<pre>\{\{ JSON\.stringify\(detail/)
  const backend = readFileSync(new URL('../../backend/app/services/operation_service.py', import.meta.url), 'utf8')
  for (const field of ["'approved_at'", "'decision_at'", "'started_at'", "'changed_fields'", "'target_name'"]) {
    assert.ok(backend.includes(field), field)
  }
  assert.doesNotMatch(backend, /'request_payload':/)
  assert.ok(safeJson({ a: 1 }).includes('"a"'))
})
