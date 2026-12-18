import test from 'node:test'
import assert from 'node:assert/strict'
import { activeRun, completedCount, pendingCards, itemLabels } from '../src/utils/operationPlan.js'
import { runStatus } from '../src/utils/agent-monitoring.js'

const operation = id => ({ operation_id: id, approval_status: 'pending' })
const item = id => ({ id, status: 'awaiting_approval', operation: operation(id) })

test('each decision leaves the other cards visible, dependents only appear after preflight', () => {
  const items = [item(1), item(2), { id: 3, status: 'planned' }]
  const run = { status: 'awaiting_approval', operation_plan: { status: 'awaiting_approval', items } }
  assert.deepEqual(pendingCards(run), [operation(1), operation(2)])
  items[0].status = 'approved'
  assert.deepEqual(pendingCards(run), [operation(2)])
  items[1].status = 'rejected'
  items[0].status = 'waiting_external'
  assert.equal(completedCount(run.operation_plan), 1)
  assert.deepEqual(pendingCards(run), [])
  items[0].status = 'succeeded'
  items[2] = item(3)
  assert.deepEqual(pendingCards(run), [operation(3)])
  run.operation_plan.status = 'planning'
  assert.deepEqual(pendingCards(run), [])
})

test('legacy approvals, external confirmation and partial completion', () => {
  assert.deepEqual(pendingCards({status:'awaiting_approval', operation:operation('old')}), [operation('old')])
  assert.deepEqual(pendingCards({status:'cancelled', operation:operation('old')}), [])
  assert.equal(activeRun('waiting_external'), true)
  assert.equal(activeRun('partial'), false)
  assert.equal(itemLabels.unknown, '结果待确认')
  assert.equal(runStatus('partial'), '部分完成')
})
