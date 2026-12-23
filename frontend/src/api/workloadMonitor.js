import api from './client'

const root = '/admin/workload-monitor'
const podPath = item => `${root}/pods/${encodeURIComponent(item.namespace)}/${encodeURIComponent(item.name)}`
export const listWorkloads = (params, signal) => api.get(`${root}/pods`, { params, signal, timeout: 50000 })
export const workloadDetail = (item, signal) => api.get(podPath(item), { params: { uid: item.uid }, signal, timeout: 50000 })
export const workloadStorage = (item, signal) => api.get(`${podPath(item)}/storage`, { params: { uid:item.uid }, signal, timeout:50000 })
export const deletePlatformPod = item => api.delete(podPath(item), { params:{uid:item.uid}, timeout:30000 })
export const workloadEvents = (item, signal) => api.get(`${podPath(item)}/events`, { params: { uid: item.uid }, signal, timeout: 50000 })
export const workloadLogs = (item, container, tail_lines, signal) => api.get(`${podPath(item)}/logs`, { params: { uid: item.uid, container, tail_lines }, signal, timeout: 50000 })
export const workloadMetrics = (item, range, signal) => api.get(`${podPath(item)}/metrics`, { params: { uid: item.uid, range }, signal, timeout: 50000 })
export const workloadOperation = (id, action, body) => action === 'delete'
  ? api.delete(`${root}/instances/${id}`, { data: body, timeout: 30000 })
  : api.post(`${root}/instances/${id}/${action}`, body, { timeout: 30000 })
export const workloadOperationStatus = id => api.get(`${root}/operations/${encodeURIComponent(id)}`)
