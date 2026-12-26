import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { summary, score, columns, cell } from '../src/utils/retrieval.js'

const step = (stage, details, status='succeeded') => ({
  stage_code:stage, status, details:{schema_version:1, stage, ...details}
})
test('retrieval scores, state and ordering remain distinct', () => {
  assert.equal(score(0), '0.000000')
  assert.equal(score(null), '未提供')
  assert.equal(score(Infinity), '未提供')
  assert.equal(summary(step('dense_search',{ returned_count:0 })), '返回 0 条')
  assert.equal(summary(step('bm25_search',{},'failed')), '处理失败')
  assert.match(summary(step('reranker',{ state:'not_configured' },'skipped')), /未配置.*沿用/)
  assert.equal(summary(step('rank_fusion',{input_count:9, total_count:7})), '9 → 7')
  assert.equal(summary(step('sent_sources',{state:'not_sent'},'skipped')), '未发送')
  assert.equal(summary(step('cited_sources',{total_count:0})), '未引用')
  assert.equal(cell({before_rank:6,after_rank:2},'delta'), '+4')
  assert.equal(cell({source_id:'K2'},'source_id'), '[K2]')
  assert.match(summary({stage_code:'dense_search'}), /历史记录/)
  assert.deepEqual(columns('rank_fusion',true), [['visible_index','当前可见序号']])
  assert.equal(summary({...step('dense_search',{returned_count:8}),details_state:'partial'}), '部分信息不可展示')
})
test('no remote list, no raw HTML, bounded details', () => {
  const view = readFileSync(new URL('../src/views/admin/AgentMonitoringView.vue', import.meta.url),'utf8')
  const component = readFileSync(new URL('../src/components/RetrievalStepDetails.vue', import.meta.url),'utf8')
  assert.doesNotMatch(view, /Langfuse 原始步骤列表/)
  assert.match(view,/loadRemote/)
  assert.match(view,/observations.get\(s.observation_id\)/)
  assert.doesNotMatch(component,/v-html/)
  assert.match(component,/明细已截断/)
  assert.match(component,/20 : 5/)
})
