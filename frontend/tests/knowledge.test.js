import test from 'node:test'
import assert from 'node:assert/strict'
import { creatorName, isPending, progressText, uploadPercent, locator, newChunkState, saveFile } from '../src/utils/knowledge.js'
import api from '../src/api/client.js'
import { chunks } from '../src/api/knowledge.js'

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
