const missing = value => value === null || value === undefined || value === '' || !Number.isFinite(value)
export const formatCpu = value => missing(value) ? '暂无指标' : value >= 1000 ? `${(value / 1000).toFixed(value % 1000 ? 2 : 0)} Core` : `${value}m`
export const formatMemory = value => missing(value) ? '暂无指标' : value >= 1024 ** 3 ? `${(value / 1024 ** 3).toFixed(2)} GiB` : `${(value / 1024 ** 2).toFixed(2)} MiB`
export const formatPercent = value => missing(value) ? '--' : `${value.toFixed(1)}%`
export const sourceStatus = status => ({ available: '正常', partial: '部分可用', unavailable: '不可用' }[status] || '暂无数据')
export const collectedAt = value => value ? new Date(value).toLocaleString('zh-CN', { hour12: false }) : '暂无数据'
export const chartValue = (value, unit) => {
  if (missing(value)) return '暂无数据'
  if (unit === 'B/s' && value >= 1048576) return (value / 1048576).toFixed(2) + ' MiB/s'
  if (unit === 'B/s' && value >= 1024) return (value / 1024).toFixed(2) + ' KiB/s'
  return Number(value.toFixed(2)) + ' ' + unit
}
