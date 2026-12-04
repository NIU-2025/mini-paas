import test from 'node:test'
import assert from 'node:assert/strict'
import { canOpenTerminal, terminalUrl } from '../src/utils/terminal.js'

test('terminal is only available for a ready running idle instance', () => {
  const row = { creation_status: 'created', desired_state: 'running', operation_status: 'idle', pod_ready: true }
  assert.equal(canOpenTerminal(row), true)
  for (const change of [{ creation_status: 'failed' }, { desired_state: 'stopped' }, { operation_status: 'restarting' }, { pod_ready: false }]) {
    assert.equal(canOpenTerminal({ ...row, ...change }), false)
  }
})

test('terminal websocket uses the current host and secure scheme', () => {
  assert.equal(terminalUrl({ protocol: 'https:', host: 'example.test' }, 7), 'wss://example.test/api/ws/instances/7/terminal')
  assert.equal(terminalUrl({ protocol: 'http:', host: 'localhost:5173' }, 7), 'ws://localhost:5173/api/ws/instances/7/terminal')
})
