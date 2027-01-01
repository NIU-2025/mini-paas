import test from 'node:test'
import assert from 'node:assert/strict'
import { hasMeaningfulDetails, wallAxis, matchingSteps, budgetText } from '../src/utils/agent-monitoring.js'

test('empty metadata, zero and budgets',()=>{
  assert.equal(hasMeaningfulDetails({started_at:1,details:{nested:{a:[]}}}),false)
  assert.equal(hasMeaningfulDetails({routing:{条数:0}}),true)
  assert.match(budgetText({actual_tokens:4200,limit_tokens:2000,excess_tokens:2200}),/超出 2200/)
})
test('parallel intervals and filter ancestry',()=>{
  const at=n=>new Date(n*1000).toISOString()
  const rows=[{id:'a',started_at:at(0),finished_at:at(10)},
    {id:'b',parent_step_id:'a',started_at:at(2),finished_at:at(6),status:'failed'},
    {id:'c',parent_step_id:'a',started_at:at(3),finished_at:at(5)},
    {id:'d',started_at:at(8),finished_at:at(2)}]
  const a=wallAxis(rows[0],rows,10000)
  assert.equal(a.slowest.step.id,'b')
  assert.equal(a.rows[2].bar.left,'30%')
  assert.equal(a.rows[3].bar,null)
  assert.deepEqual(matchingSteps(rows,'failed'),rows.slice(0,2))
})

test('tool views preserve unknown totals and zero retained rows', async () => {
  const { budgetText } = await import('../src/utils/agent-monitoring.js')
  const text = budgetText({ scope:'single_tool', reason:'placeholder', returned:0, after_tokens:49 })
  assert.match(text, /仅保留执行状态/)
  assert.match(text, /未知.*保留 0 项/)
  assert.match(text, /裁剪后 49/)
})
