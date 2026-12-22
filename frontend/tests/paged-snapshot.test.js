import test from 'node:test'
import assert from 'node:assert/strict'
import { readPagedSnapshot } from '../src/utils/pagedSnapshot.js'

test('snapshot reads all pages, rejects repeated pages and supports cancellation', async () => {
  const pages = [{ items: [{ id: 1 }, { id: 2 }], total: 3 }, { items: [{ id: 3 }], total: 3 }]
  assert.deepEqual((await readPagedSnapshot(async page => pages[page - 1], 2)).map(row => row.id), [1, 2, 3])
  await assert.rejects(readPagedSnapshot(async () => ({ items: [{ id: 1 }, { id: 2 }] }), 2))
  assert.equal(await readPagedSnapshot(async () => pages[0], 2, () => false), null)
})
