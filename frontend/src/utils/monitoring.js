const missing = value => value === null || value === undefined || value === '' || !Number.isFinite(value)
export const formatCpu = value => missing(value) ? '暂无指标' : value >= 1000 ? `${(value / 1000).toFixed(value % 1000 ? 2 : 0)} Core` : `${value}m`
export const formatMemory = value => missing(value) ? '暂无指标' : value >= 1024 ** 3 ? `${(value / 1024 ** 3).toFixed(2)} GiB` : `${(value / 1024 ** 2).toFixed(2)} MiB`
export const formatPercent = value => missing(value) ? '--' : `${value.toFixed(1)}%`
export const sourceStatus = status => ({ available: '正常', partial: '部分可用', unavailable: '不可用' }[status] || '暂无数据')

// An empty matrix is a successful query. An empty workspace skips Prometheus entirely.
export function trendSourceStatus(result, failed) {
  if (failed) return 'unavailable'
  if (result?.status === 'no_data') return result.data ? 'available' : undefined
  return result?.status
}

export const collectedAt = value => value ? new Date(value).toLocaleString('zh-CN', { hour12: false }) : '暂无数据'
export const chartValue = (value, unit) => {
  if (missing(value)) return '暂无数据'
  if (unit === 'B/s' && value >= 1048576) return (value / 1048576).toFixed(2) + ' MiB/s'
  if (unit === 'B/s' && value >= 1024) return (value / 1024).toFixed(2) + ' KiB/s'
  return Number(value.toFixed(2)) + ' ' + unit
}

export function latestSample(times, values) {
  if (!times || !values) return null
  for (let i = Math.min(times.length, values.length) - 1; i >= 0; i--) {
    if (Number.isFinite(values[i]) && Number.isFinite(times[i])) {
      return { value: values[i], time: times[i], delayed: i < times.length - 1 }
    }
  }
  return null
}

export function sampleTime(sample) {
  if (!sample) return '暂无指标'
  const now = Date.now()
  const date = new Date(sample.time * 1000)
  const delayed = sample.delayed || now - date.getTime() > 120000
  return delayed ? '采样延迟 · ' + collectedAt(date) : '采样 ' + date.toLocaleTimeString('zh-CN', { hour12: false })
}

export function combinedStatus(statuses) {
  const known = statuses.filter(Boolean)
  if (!known.length) return undefined
  if (known.every(v => v === 'unavailable')) return 'unavailable'
  return known.every(v => v === 'available') ? 'available' : 'partial'
}

export function usageLabel(percent, capacity, divisor, unit) {
  if (!Number.isFinite(capacity) || capacity <= 0) return '容量暂无指标'
  const total = capacity / divisor
  const label = Number(total.toFixed(2)) + ' ' + unit
  if (!Number.isFinite(percent)) return '容量 ' + label
  return '约 ' + (total * percent / 100).toFixed(2) + ' / ' + label
}

// node.pod_count excludes terminal Pods but includes Pending and Unknown.
// The overview returns every non-running active Pod in abnormal_pods.
export function runningByNode(overview) {
  const counts = new Map()
  if (!Array.isArray(overview?.abnormal_pods)) return counts
  for (const node of overview.nodes) {
    if (Number.isInteger(node.pod_count)) counts.set(node.name, node.pod_count)
  }
  for (const pod of overview.abnormal_pods) {
    if (counts.has(pod.node_name) && !['Running', 'Failed', 'Succeeded'].includes(pod.phase)) {
      counts.set(pod.node_name, counts.get(pod.node_name) - 1)
    }
  }
  return counts
}
