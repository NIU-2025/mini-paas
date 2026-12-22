import test from 'node:test'
import assert from 'node:assert/strict'
import { instanceOperationUncertain, validInstanceName, instancePayload, validResourceSize } from '../src/utils/instances.js'

test('network failures and service unavailability leave the operation outcome uncertain', () => {
  assert.equal(instanceOperationUncertain({}), true)
  assert.equal(instanceOperationUncertain({ response: { status: 503 } }), true)
  assert.equal(instanceOperationUncertain({ response: { status: 409 } }), false)
  assert.equal(instanceOperationUncertain({ response: { status: 422 } }), false)
})

test('instance name uses bounded DNS label format', () => {
  for (const name of ['', 'UPPER', '-a', 'a-', 'a'.repeat(41)]) assert.equal(validInstanceName(name), false)
  assert.equal(validInstanceName('python-dev'), true)
})
test('custom values must be integers inside server-provided limits', () => {
  assert.equal(validResourceSize(750, 250, 1000), true)
  for (const n of [null, 249, 1001, 500.5, '500']) assert.equal(validResourceSize(n, 250, 1000), false)
  assert.equal(validResourceSize(500, undefined, 1000), false)
})
test('creation payload contains only server-allowed fields', () => {
  assert.deepEqual(instancePayload({ name: 'dev', image_id: 3, cpu_millicores: 500, memory_mib: 512,
    storage_gib: 5, namespace: 'bob', image_ref: 'bad' }),
    { name: 'dev', image_id: 3, cpu_millicores: 500, memory_mib: 512, storage_gib: 5, ssh_enabled: false })
  assert.equal(instancePayload({ ssh_enabled: true }).ssh_enabled, true)
})
