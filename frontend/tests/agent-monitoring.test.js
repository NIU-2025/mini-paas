import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { createSSRApp, h } from 'vue'
import { renderToString } from 'vue/server-renderer'
import { parse } from 'vue/compiler-sfc'
import api from '../src/api/client.js'
import { monitoringApi } from '../src/api/agent.js'
import { filterToolsByRisk, formatRunTime, formatSeconds, formatTokens, loadRunPage, coverage, niceTimeAxis, rate, seconds, runPageSize, runSequence, runStatus, statusTone, timelineChart, traceName, traceType, wallAxis } from '../src/utils/agent-monitoring.js'

test('trace names and types use Chinese fallbacks', () => {
  assert.deepEqual(['agent_run', 'load_context', 'model_call', 'tool_dispatch', 'other'].map(traceName),
    ['助手执行流程', '整理对话信息', '模型推理', '工具调用', '其他处理步骤'])
  assert.deepEqual(['GENERATION', 'SPAN', 'other'].map(traceType), ['模型调用', '执行步骤', '其他类型'])
})

test('run statuses and visible sequences are readable', () => {
  assert.deepEqual(['queued', 'running', 'succeeded', 'failed', 'cancelled', 'interrupted', 'other'].map(runStatus),
    ['排队中', '运行中', '已成功', '失败', '已取消', '已中断', '未知状态'])
  assert.deepEqual(['preparing_approval', 'awaiting_approval', 'resume_pending'].map(runStatus),
    ['准备审批', '等待确认', '等待恢复'])
  assert.equal(runPageSize, 10)
  assert.deepEqual([runSequence(50, 1, 0), runSequence(50, 1, 9), runSequence(50, 2, 0), runSequence(50, 5, 9)],
    ['第 50 次', '第 41 次', '第 40 次', '第 1 次'])
})

test('rows distinguish unknown, pending and zero usage', () => {
  for (const v of [null, -1, '2', Infinity, 0.5]) assert.equal(formatTokens(v), '未提供')
  assert.equal(formatTokens(2031614), '2,031.614 K')
  assert.equal(formatTokens(500), '0.500 K')
  assert.equal(formatTokens(0), '0.000 K')
  assert.equal(formatTokens(Number.MAX_SAFE_INTEGER), '9,007,199,254,740.991 K')
  assert.equal(coverage({ completeness:'partial' }), '部分统计')
  assert.equal(rate(0,0), '暂无')
  assert.equal(seconds(500), '0.500 秒')
})

test('role-specific requests, server pagination and out-of-bounds refresh', async t => {
  const calls = []
  t.mock.method(api, 'get', async (path, { params }) => {
    calls.push([path, params])
    return { data: { total: 11, page: params.page } }
  })
  const personal = monitoringApi(false)
  assert.equal((await loadRunPage(personal.runs, 3)).page, 2)
  await personal.trace('abc', 'next')
  assert.deepEqual(calls, [
    ['/agent/runs', { page: 3, page_size: 10 }], ['/agent/runs', { page: 2, page_size: 10 }],
    ['/agent/runs/abc/trace', { cursor: 'next' }],
  ])
  const admin = monitoringApi(true)
  await loadRunPage(admin.runs, 2)
  await admin.trace('abc')
  assert.deepEqual(calls.slice(3), [['/admin/agent/runs', { page: 2, page_size: 10 }], ['/admin/agent/runs/abc/trace', {}]])
})

test('shared monitoring keeps username admin-only and delegates audits to tool management', async () => {
  const source = readFileSync(new URL('../src/views/admin/AgentMonitoringView.vue', import.meta.url), 'utf8')
  const template = parse(source).descriptor.template.content
  for (const admin of [true, false]) {
    const app = createSSRApp({
      template,
      setup: () => ({
        admin, metrics: null, stats: [], fields: [], rows: [], ranges: [], run: null, timeline: [], remote: null,
        operationFilters: {}, filters: {}, executions: [], operationAudits: [],
        tools: [], toolFilters: { risk: 'all' }, toolPage: 1, pagedTools: [], filteredTools: [],
        readToolCount: 0, writeToolCount: 0, riskOptions: [],
        operationTotal: 0, executionTotal: 0, statusTone, runPageSize, formatSeconds,
      }),
    })
    // Render the page without mounting browser-only Element Plus widgets.
    app.config.warnHandler = () => {}
    app.directive('loading', {})
    for (const tag of new Set(template.match(/el-[a-z-]+/g))) {
      app.component(tag, { setup: (_, { attrs, slots }) => () => h('div', tag === 'el-table-column' ? attrs.label : slots.default?.()) })
    }
    const html = await renderToString(app)
    for (const text of ['最近运行', '助手监控']) assert.ok(html.includes(text))
    for (const text of ['用户名']) assert.equal(html.includes(text), admin)
    for (const text of ['业务操作审计', '工具审计', '工具状态']) assert.equal(html.includes(text), false)
  }
})

test('trace coverage merges parallel work and excludes approval waits', async () => {
  const { traceTiming, tokenCoverage } = await import('../src/utils/agent-monitoring.js')
  const time = ms => new Date(ms).toISOString()
  const span = (id,a,b) => ({ id, started_at:time(a), finished_at:time(b) })
  const result = traceTiming({ started_at:time(0), duration_ms:10000, approval_wait_ms:2000 }, [
    span('parent',1000,5000), span('child',2000,3000), span('other',4000,6000),
    { ...span('wait',6000,8000), step_kind:'approval' }, span('resume',8000,12000),
  ])
  assert.equal(result.covered,9000)
  assert.equal(result.uncovered,1000)
  assert.equal(tokenCoverage({ completeness:'partial', complete_calls:2, calls:3 }), '部分统计（2/3 次完整）')
})

test('timeline axis uses round ticks and keeps short steps visible with numeric columns', () => {
  const scale = niceTimeAxis(23000)
  assert.equal(scale.width, 25000)
  assert.deepEqual(scale.ticks.map(t => t.label), ['0 毫秒', '5 秒', '10 秒', '15 秒', '20 秒', '25 秒'])
  const time = ms => new Date(ms).toISOString()
  const run = { started_at: time(0), finished_at: time(23000) }
  const steps = [
    { id: 'fast', started_at: time(0), finished_at: time(3), status: 'succeeded', duration_ms: 3 },
    { id: 'slow', started_at: time(1000), finished_at: time(12025), status: 'succeeded', duration_ms: 11025 },
    { id: 'skip', started_at: time(12025), finished_at: time(12025), status: 'skipped', duration_ms: 0 },
  ]
  const chart = timelineChart(run, wallAxis(run, steps, 23000), 23000)
  assert.equal(chart.total, 23000)
  assert.equal(chart.rows.length, 3)
  assert.equal(chart.rows[0].startOffset, 0)
  assert.equal(chart.rows[0].elapsed, 3)
  assert.equal(chart.rows[0].short, true)
  assert.equal(chart.rows[0].tone, 'success')
  assert.equal(chart.rows[1].startOffset, 1000)
  assert.equal(chart.rows[1].elapsed, 11025)
  assert.equal(chart.rows[1].short, false)
  assert.equal(chart.rows[2].reason, '已跳过')
  assert.equal(chart.rows[2].barStyle, null)
  assert.match(chart.rows[1].startText, /^\d{4}-\d{2}-\d{2} /)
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

test('only remote trace uses the long request timeout', async t => {
  const options = []
  t.mock.method(api, 'get', async (path, config) => { options.push([path, config]); return { data:{} } })
  const client = monitoringApi(false)
  await client.metrics({days: 7})
  await client.detail('abc','steps',1)
  await client.trace('abc')
  assert.deepEqual(options.map(([path]) => path), ['/agent/metrics','/agent/runs/abc/steps','/agent/runs/abc/trace'])
  assert.deepEqual(options.map(([,config]) => config.timeout), [undefined, undefined, 70000])
})

test('tool catalog accepts an array and distinguishes request failure', async () => {
  const { loadToolCatalog } = await import('../src/utils/agent-monitoring.js')
  const tools = [{ name: 'plan_instance_operations', enabled: false, reason: '检查点配置缺失' }]
  assert.deepEqual(await loadToolCatalog(async () => tools), tools)
  await assert.rejects(loadToolCatalog(async () => { throw new Error('unavailable') }))
  await assert.rejects(loadToolCatalog(async () => ({ items: tools })))
  const view = readFileSync(new URL('../src/views/admin/ToolManagementView.vue', import.meta.url), 'utf8')
  assert.match(view, /v-if="error"/)
  assert.match(view, /v-loading="busy"/)
  assert.match(view, /row.enabled/)
})

test('status tones and risk filters drive the new table tags', () => {
  assert.deepEqual(['succeeded', 'failed', 'partial', 'running', 'other'].map(statusTone),
    ['success', 'danger', 'warning', 'info', 'info'])
  const tools = [{ name: 'a', risk_level: 'read' }, { name: 'b', risk_level: 'write' }]
  assert.deepEqual(filterToolsByRisk(tools, 'all').map(t => t.name), ['a', 'b'])
  assert.deepEqual(filterToolsByRisk(tools, 'read').map(t => t.name), ['a'])
  assert.deepEqual(filterToolsByRisk(tools, 'write').map(t => t.name), ['b'])
})

test('monitoring tables paginate at ten rows and dialogs open centered', () => {
  const view = readFileSync(new URL('../src/views/admin/AgentMonitoringView.vue', import.meta.url), 'utf8')
  const toolsView = readFileSync(new URL('../src/views/admin/ToolManagementView.vue', import.meta.url), 'utf8')
  assert.match(view, /loadRunPage\(/)
  assert.match(toolsView, /v-model:current-page="toolPage"/)
  assert.match(toolsView, /v-model:current-page="operationFilters\.page"/)
  assert.match(toolsView, /v-model:current-page="filters\.page"/)
  assert.match(view, /align-center append-to-body title="链路详情"/)
  const theme = readFileSync(new URL('../src/styles/theme.css', import.meta.url), 'utf8')
  assert.match(theme, /\.el-overlay-dialog \{ display: flex; align-items: center; justify-content: center; \}/)
  assert.doesNotMatch(theme, /margin: 16px auto !important/)
  assert.match(theme, /\.table-actions \.el-button\.is-link/)
})

test('admin audit endpoints expose a total for real pagination', () => {
  const source = readFileSync(new URL('../../backend/app/api/admin_agent.py', import.meta.url), 'utf8')
  assert.equal((source.match(/'total': total/g) || []).length, 2)
})

test('approval and observation are distinct and polling backs off before stopping', async () => {
  const { statusLabel, statusRetryDelay, attemptLabel } = await import('../src/utils/platformOperation.js')
  assert.equal(statusLabel('accepted'), '已受理')
  assert.equal(statusLabel('completed'), '已核验完成')
  assert.equal(attemptLabel({ execution_status: 'unknown', operation_id: 'op-1' }), '待核验')
  assert.deepEqual([0, 1, 2, 7, 8].map(n => statusRetryDelay(n)), [3000, 6000, 12000, 60000, null])
  assert.equal(statusRetryDelay(1, 4000), 8000)
})
