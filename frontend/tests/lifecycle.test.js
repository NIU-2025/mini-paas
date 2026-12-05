import test from 'node:test'
import assert from 'node:assert/strict'
import { instanceState, instancePresentation, isTransitioning } from '../src/utils/lifecycle.js'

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

test('status text, colour and overview category share lifecycle precedence', () => {
  const base = { creation_status: 'created', operation_status: 'idle', desired_state: 'running', pod_ready: true, pod_phase: 'Running' }
  assert.deepEqual(instancePresentation(base), { text: '运行中', tone: 'success', category: 'running' })
  assert.equal(instancePresentation({ ...base, desired_state: 'stopped' }).category, 'stopped')
  assert.equal(instancePresentation({ ...base, operation_status: 'restarting' }).tone, 'processing')
  assert.equal(instancePresentation({ ...base, operation_status: 'deleting' }).category, null)
  assert.equal(instancePresentation({ ...base, creation_status: 'failed' }).tone, 'danger')
  assert.equal(instancePresentation({ ...base, creation_status: 'failed', operation_status: 'cleanup_pending' }).tone, 'warning')
  assert.equal(instancePresentation({ ...base, pod_ready: false, pod_phase: 'Pending', container_waiting_reason: 'ImagePullBackOff' }).category, 'error')
  assert.equal(instancePresentation({ ...base, pod_ready: false, pod_phase: 'Pending' }).tone, 'warning')
  assert.equal(instancePresentation({ ...base, pod_ready: false, pod_phase: 'Unknown' }).tone, 'neutral')
})
