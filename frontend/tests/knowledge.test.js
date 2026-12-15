import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import zhCn from 'element-plus/dist/locale/zh-cn.mjs'
import { creatorName, isPending, progressText, uploadPercent, locator, newChunkState, saveFile, reportView, snapshotMetrics, snapshotValue } from '../src/utils/knowledge.js'
import api from '../src/api/client.js'
import { chunks, reportSnapshot } from '../src/api/knowledge.js'

test('only successful tasks open the corresponding snapshot or exact report version', async t => {
  const row = { report_type: 'snapshot', status: 'succeeded' }
  assert.equal(reportView(row), 'snapshot')
  assert.equal(reportView({ ...row, status: 'failed' }), null)
  for (const report_type of ['platform_weekly_report', 'user_weekly_report', 'platform_monthly_report']) {
    const report = { report_type, document_id: 2, version_id: 5, status: 'succeeded' }
    assert.equal(reportView(report), 'report')
    for (const missing of [{ document_id: null }, { version_id: null }, { status: 'failed' }]) {
      assert.equal(reportView({ ...report, ...missing }), null)
    }
  }
  t.mock.method(api, 'get', path => path)
  assert.equal(await reportSnapshot(9), '/knowledge/reports/9/snapshot')
})

test('snapshot daily averages and missing measurements are not confused with zero', () => {
  const [cpu, memory] = snapshotMetrics({ cpu: { count: 2, sum: 9, coverage: 0.75 }, memory: { count: 0, sum: null } })
  assert.equal(cpu.average, 4.5)
  assert.equal(cpu.coverageText, '75%')
  assert.equal(snapshotValue(memory.average), '—')
  assert.equal(memory.coverageText, '—')
  assert.equal(snapshotValue(0), '0')
})

test('Element Plus calendar and pagination use global Simplified Chinese', () => {
  const entry = readFileSync(new URL('../src/main.js', import.meta.url), 'utf8')
  assert.match(entry, /use\(ElementPlus, \{ locale: zhCn \}\)/)
  assert.match(zhCn.el.datepicker.month12, /月/)
  assert.match(zhCn.el.datepicker.weeks.sun, /日/)
  assert.match(zhCn.el.pagination.total, /共/)
})

test('browser and task progress are independent', () => {
  assert.equal(uploadPercent({ loaded: 64, total: 128 }), 50)
  assert.equal(uploadPercent({ loaded: 128, total: 128 }), 100)
  assert.equal(isPending({ status: 'embedding' }), true)
  assert.equal(progressText({ status: 'embedding' }), '生成向量')
  assert.equal(progressText({ status: 'indexing' }), '写入向量库')
  for (const status of ['failed', 'cancelled', 'succeeded']) assert.equal(isPending({ status }), false)
  assert.equal(progressText({ status: 'failed', error_message: '识别失败' }), '识别失败')
})
test('chunk panel starts closed and keeps version and page in requests', async t => {
  assert.deepEqual(newChunkState().open, [])
  assert.equal(locator({ sheet: 'A', rows: [1, 2] }), '工作表 A · 行 1–2')
  t.mock.method(api, 'get', (path, options) => ({ path, ...options }))
  assert.deepEqual(await chunks(4, 8, 2), { path: '/knowledge/documents/4/versions/8/chunks', params: { page: 2, page_size: 5 } })
})
test('download uses original filename', () => {
  let clicked = false
  const link = { click: () => { clicked = true } }
  globalThis.document = { createElement: () => link }
  try {
    saveFile(new Blob(['test']), '手册.txt')
    assert.ok(clicked)
    assert.equal(link.download, '手册.txt')
  } finally { delete globalThis.document }
})
test('document creator is independent of ownership', () => {
  assert.equal(creatorName({ creator_username: 'admin', owner_username: null }), 'admin')
  assert.equal(creatorName({ creator_username: null, owner_username: 'alice' }), '—')
  assert.equal(creatorName({ creator_username: 'bob', owner_username: 'alice' }), 'bob')
})
