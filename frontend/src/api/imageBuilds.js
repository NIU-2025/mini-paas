import api from './client'

const root = '/admin/image-builds'
export const capabilities = () => api.get('/admin/image-build-capabilities')
export const plan = spec => api.post(root + '/plan', spec, { timeout: 120000 })
export const tasks = page => api.get(root, { params: { page } })
export const detail = id => api.get(root + '/' + id)
export const logs = (id, live = false) => api.get(root + '/' + id + '/logs', { params: { live } })
export const decide = (task, action) => api.post(root + '/' + task.id + '/' + action, null, {
  params: { operation_id: task.operation_id }
})
export const status = (id, signal) => api.get(root + '/' + id + '/status', { signal })
