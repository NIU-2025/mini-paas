import api from './client'
export const getInstanceOptions = () => api.get('/instances/options')
export const getInstances = () => api.get('/instances')
export const getInstance = id => api.get(`/instances/${id}`)
export const createInstance = data => api.post('/instances', data, { timeout: 30000 })
