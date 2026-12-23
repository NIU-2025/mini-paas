import api from './client'
const root = '/admin/platform'
const target = row => `${root}/controllers/${encodeURIComponent(row.kind)}/${encodeURIComponent(row.namespace)}/${encodeURIComponent(row.name)}`
export const listControllers = params => api.get(`${root}/controllers`, { params, timeout: 50000 })
export const readController = row => api.get(target(row), { timeout: 30000 })
export const checkController = (row, body) => api.post(`${target(row)}/check`, body, { timeout: 30000 })
export const saveController = (row, body) => api.put(target(row), body, { timeout: 30000 })
export const listStorage = (kind, params, signal) => api.get(`${root}/storage/${kind}`, { params, signal, timeout: 50000 })
export const storageDetail = (kind, row) => api.get(`${root}/storage/${kind}/${encodeURIComponent(row.name)}`, { params:{ namespace:row.namespace || '', uid:row.uid }, timeout:50000 })
export const sampleStorage = (row, signal) => api.post(`${root}/storage/pvc/${encodeURIComponent(row.namespace)}/${encodeURIComponent(row.name)}/sample`, null, { params:{uid:row.uid}, signal, timeout:60000 })
