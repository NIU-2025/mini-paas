export const formatQuotaCpu = value => Number.isFinite(value) ? `${value / 1000} 核` : '暂无'
export const formatQuotaMemory = value => {
  if (!Number.isFinite(value)) return '暂无'
  return value >= 1024 && value % 1024 === 0 ? `${value / 1024} GiB` : `${value} MiB`
}
export const formatQuotaStorage = value => Number.isFinite(value) ? `${value} GiB` : '暂无'
