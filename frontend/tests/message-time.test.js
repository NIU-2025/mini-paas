import test from 'node:test'
import assert from 'node:assert/strict'
import { formatMessageTime } from '../src/utils/messageTime.js'

test('UTC times are displayed in Shanghai, including midnight rollover', () => {
  assert.equal(formatMessageTime('2026-12-17T16:01:02Z'), '2026-12-18 00:01:02')
  assert.equal(formatMessageTime('2026-12-17T16:01:02'), '2026-12-18 00:01:02')
  assert.equal(formatMessageTime(null), '')
  assert.equal(formatMessageTime('bad'), '')
})
