import test from 'node:test'
import assert from 'node:assert/strict'
import { formatQuotaCpu, formatQuotaMemory, formatQuotaStorage } from '../src/utils/quota.js'

test('quota units preserve the integer resource amounts', () => {
  assert.equal(formatQuotaCpu(500), '0.5 核')
  assert.equal(formatQuotaCpu(1), '0.001 核')
  assert.equal(formatQuotaMemory(2048), '2 GiB')
  assert.equal(formatQuotaMemory(1537), '1537 MiB')
  assert.equal(formatQuotaStorage(0), '0 GiB')
  assert.equal(formatQuotaCpu(undefined), '暂无')
})
