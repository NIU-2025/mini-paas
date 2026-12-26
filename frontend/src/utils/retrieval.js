const stages = {
  dense_search:'向量召回', bm25_search:'BM25 召回', rank_fusion:'RRF 融合', retrieval_auth:'召回权限复核',
  reranker:'重排序', evidence_selection:'二次复核与最终 Top K', initial_pack:'初次证据打包',
  tool_pack:'工具预算与来源编号', selection_budget:'筛选前预算', selected_sources:'模型筛选结果',
  answer_budget:'回答前预算', sent_sources:'回答模型实际收到的证据', cited_sources:'最终回答引用'
}
export const retrievalName = name => Object.hasOwn(stages, name) ? stages[name] : null
export const score = value => Number.isFinite(value) ? value.toFixed(6) : '未提供'
export const snapshot = step => step.details?.schema_version === 1 && step.details.stage === step.stage_code ? step.details : null
export function summary(step) {
  if (!retrievalName(step.stage_code)) return ''
  const d = snapshot(step)
  if (!d) return step.details_state === 'unavailable' ? '明细不可用' : '历史记录未采集检索明细'
  if (step.details_state === 'partial') return '部分信息不可展示'
  const rerank = step.stage_code === 'reranker'
  if (step.status === 'cancelled') return '已取消'
  if (step.status === 'failed' || ['failed','unavailable','forbidden'].includes(d.state))
    return rerank ? '重排不可用，沿用融合顺序' : '处理失败'
  if (d.state === 'not_configured') return '未配置，沿用融合顺序'
  if (d.state === 'not_sent') return '未发送'
  if (step.status === 'skipped') return rerank ? '未执行，沿用融合顺序' : '未执行'
  if (d.state === 'budget_exhausted') return '预算不足'
  if (d.state === 'unknown') return '结果未知'
  if (d.state === 'no_data') return '无可用文档'
  if (d.state === 'no_match') return '未匹配到片段'
  if (Number.isInteger(d.returned_count)) return '返回 ' + d.returned_count + ' 条'
  if (Number.isInteger(d.input_count) && Number.isInteger(d.total_count) && step.stage_code === 'rank_fusion')
    return (d.state === 'single_channel' ? '单路降级 · ' : '') + d.input_count + ' → ' + d.total_count
  if (d.total_count === 0 && step.stage_code === 'cited_sources') return '未引用'
  return Number.isInteger(d.total_count) ? d.total_count + ' 条' : '数量未记录'
}
export function columns(stage, partial) {
  if (partial) return [['visible_index','当前可见序号']]
  return ({
    dense_search:[['accepted_rank','有效排名'],['score','余弦分数']],
    bm25_search:[['accepted_rank','有效排名'],['score','BM25 分数']],
    rank_fusion:[['dense_rank','向量排名'],['bm25_rank','BM25 排名'],['rrf_score','RRF 分数'],['fusion_rank','融合排名']],
    reranker:[['before_rank','重排前'],['after_rank','重排后'],['delta','名次变化'],['relevance_score','相关性分数']],
    retrieval_auth:[['rank','复核后排名']], evidence_selection:[['rank','保留排名']]
  })[stage] || [['source_id','来源']]
}
export function cell(row, key) {
  if (key.endsWith('score')) return score(row[key])
  if (key === 'delta') {
    if (!row.before_rank || !row.after_rank) return '未记录'
    const diff = row.before_rank - row.after_rank
    return diff > 0 ? '+' + diff : String(diff)
  }
  if (key === 'source_id' && row[key]) return '[' + row[key] + ']'
  return row[key] ?? '—'
}
