const missing = value => value === null || value === undefined || value === '' || !Number.isFinite(value)
export const formatCpu = value => missing(value) ? '暂无指标' : value >= 1000 ? `${(value / 1000).toFixed(value % 1000 ? 2 : 0)} Core` : `${value}m`
export const formatMemory = value => missing(value) ? '暂无指标' : value >= 1024 ** 3 ? `${(value / 1024 ** 3).toFixed(2)} GiB` : `${(value / 1024 ** 2).toFixed(2)} MiB`
export const formatPercent = value => missing(value) ? '--' : `${value.toFixed(1)}%`
