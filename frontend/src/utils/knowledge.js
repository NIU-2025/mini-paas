export const types = { technical_document: '技术文档', manual: '使用手册', user_weekly_report: '用户周报', platform_weekly_report: '平台周报', platform_monthly_report: '平台月报' }
export const labels = {
  collecting: '采集数据', waiting_snapshot: '等待日快照', generating: '生成分析', rendering: '生成 Markdown', ingesting: '等待知识入库',
  snapshot: '每日快照', pruned: '已清理索引', partial: '部分覆盖', no_data: '暂无日快照', available: '完整', degraded: '仅统计',
  queued: '排队中', validating: '校验文件', parsing: '解析文档', ocr: '识别图片文字', cleaning: '清理内容',
  chunking: '切分文本', embedding: '生成向量', indexing: '写入向量库', verifying: '核对入库结果',
  succeeded: '已完成', failed: '失败', cancelled: '已取消', active: '已入库', superseded: '历史版本',
  processing: '处理中', running: '进行中', pending: '等待中', skipped: '无需处理', empty: '未识别到文字'
}
export const isPending = task => !!task && !['succeeded', 'failed', 'cancelled'].includes(task.status)
export const uploadPercent = ({ loaded, total }) => total ? Math.min(100, Math.round(100 * loaded / total)) : 0
export const progressText = task => task.status === 'queued' && task.error_message
  ? task.error_message + '，等待自动重试'
  : task.status === 'failed' ? task.error_message || '处理失败，请重试' : labels[task.status]
export const newChunkState = () => ({ open: [], page: 1, items: [], total: 0 })
export function locator(info) {
  const names = { page: '页码', heading: '标题', sheet: '工作表', rows: '行', table: '表格', slide: '幻灯片' }
  return Object.entries(info).filter(([key, value]) => names[key] && value)
    .map(([key, value]) => names[key] + ' ' + (Array.isArray(value) ? value.join('–') : value)).join(' · ') || '正文'
}
export function saveFile(blob, filename) {
  const url = URL.createObjectURL(blob)
  const link = document.createElement('a')
  link.href = url
  link.download = filename
  try { link.click() } finally { setTimeout(() => URL.revokeObjectURL(url), 1000) }
}
export function message(error) {
  const response = error.response
  if (response?.status === 413) return '文件过大，请压缩或拆分后上传'
  const detail = response?.data?.detail
  return typeof detail === 'string' ? detail : '操作未完成，请检查网络或刷新后重试'
}

export function creatorName(row) {
  return row.creator_username || '—'
}

export function reportView(row) {
  if (row.status !== 'succeeded') return null
  if (row.report_type === 'snapshot') return 'snapshot'
  return row.document_id && row.version_id ? 'report' : null
}

export function snapshotValue(value, unit = '') {
  return Number.isFinite(value) ? value.toLocaleString('zh-CN', { maximumFractionDigits: 4 }) + unit : '—'
}

export function snapshotMetrics(metrics = {}) {
  return Object.entries(metrics).map(([key, data]) => ({
    ...data, key, average: data.count > 0 && Number.isFinite(data.sum) ? data.sum / data.count : null,
    coverageText: snapshotValue(Number.isFinite(data.coverage) ? data.coverage * 100 : null, '%'),
  }))
}
