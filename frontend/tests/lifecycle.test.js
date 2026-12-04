import test from 'node:test'
import assert from 'node:assert/strict'
import { instanceState, isTransitioning } from '../src/utils/lifecycle.js'

test('cleanup and creation status take precedence over pod readiness', () => {
  assert.equal(instanceState({ operation_status: 'cleanup_pending', creation_status: 'failed', pod_ready: true }), '清理待重试')
  assert.equal(instanceState({ operation_status: 'idle', creation_status: 'provisioning', pod_ready: true }), '创建中')
  assert.equal(instanceState({ operation_status: 'idle', creation_status: 'created', desired_state: 'stopped', pod_ready: false }), '已停止')
})

test('only transitional operations trigger polling', () => {
  assert.equal(isTransitioning({ creation_status: 'provisioning', operation_status: 'idle' }), true)
  assert.equal(isTransitioning({ creation_status: 'created', operation_status: 'restarting' }), true)
  assert.equal(isTransitioning({ creation_status: 'created', operation_status: 'idle' }), false)
})
