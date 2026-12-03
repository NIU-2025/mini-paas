import api from './client'
const options = config => ({ timeout: 50000, ...config })
export const getAdminMonitoringOverview = config => api.get('/admin/monitoring/overview', options(config))
export const getAdminNodeDetail = (name, config) => api.get(`/admin/monitoring/nodes/${encodeURIComponent(name)}`, options(config))
export const getAdminNamespacePods = (name, config) => api.get(`/admin/monitoring/namespaces/${encodeURIComponent(name)}/pods`, options(config))
export const getWorkspaceMonitoring = config => api.get('/monitoring/workspace', options(config))
