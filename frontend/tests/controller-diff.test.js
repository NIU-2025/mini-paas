import test from 'node:test'
import assert from 'node:assert/strict'
import { displayValue, inlineParts, lineDiff, valueType } from '../src/utils/controller-diff.js'

test('line comparison preserves separated edits and both complete inputs', () => {
  const before = 'first\nold\nunchanged\nprevious\nlast'
  const after = 'first\nnew\nunchanged\nnext\nlast'
  const rows = lineDiff(before, after)
  assert.deepEqual(rows.filter(r => r.leftNo).map(r => r.left), before.split('\n'))
  assert.deepEqual(rows.filter(r => r.rightNo).map(r => r.right), after.split('\n'))
  assert.equal(rows.filter(r => r.type === 'change').length, 2)
})

test('large input fallback never truncates either side', () => {
  const before = Array.from({ length: 1100 }, (_, i) => `a${i}`).join('\n')
  const after = Array.from({ length: 1100 }, (_, i) => `b${i}`).join('\n')
  const rows = lineDiff(before, after)
  assert.equal(rows.length, 1100)
  assert.equal(rows.at(-1).left, 'a1099')
  assert.equal(rows.at(-1).right, 'b1099')
})

test('missing values differ from null and inline change identifies image tag', () => {
  assert.equal(displayValue(false, null), '（不存在）')
  assert.equal(displayValue(true, null), 'null')
  assert.notEqual(valueType(true, '1'), valueType(true, 1))
  const [old, next] = inlineParts('image:v0.3.6', 'image:v0.3.7')
  assert.equal(old[1], '6')
  assert.equal(next[1], '7')
})
