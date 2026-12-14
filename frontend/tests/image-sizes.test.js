import test from 'node:test'
import assert from 'node:assert/strict'
import { formatImageSize, loadImageSizes } from '../src/utils/imageSizes.js'

test('sizes use binary units and distinguish missing data from zero', () => {
  assert.equal(formatImageSize(0), '0 B')
  assert.equal(formatImageSize(1024), '1 KiB')
  assert.equal(formatImageSize(1024 ** 2 * 1.25), '1.25 MiB')
  assert.equal(formatImageSize(1024 ** 3 * 2), '2 GiB')
  for (const value of [null, -1, undefined]) assert.equal(formatImageSize(value), '—')
})

test('batch loading pins built images and continues after a failed batch', async () => {
  const rows = Array.from({ length: 8 }, (_, i) => ({ image_ref: 'dev:' + i }))
  rows.push({ image_ref: 'built:tag', image_digest: 'sha256:abc' })
  const batches = []
  await loadImageSizes(rows, async refs => {
    batches.push(refs)
    if (refs.length === 8) throw new Error()
    return { data: { sizes: { 'built:tag@sha256:abc': 5000 } } }
  }, new AbortController().signal)
  assert.deepEqual(batches.map(b => b.length), [8, 1])
  assert.equal(rows[0].size_bytes, null)
  assert.equal(rows[8].size_bytes, 5000)
})
