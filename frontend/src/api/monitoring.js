import api from './client'
const options = config => ({ timeout: 50000, ...config })
export const getAdminMonitoringOverview = config => api.get('/admin/monitoring/overview', options(config))
export const getAdminNodeDetail = (name, config) => api.get(`/admin/monitoring/nodes/${encodeURIComponent(name)}`, options(config))
export const getAdminNamespacePods = (name, config) => api.get(`/admin/monitoring/namespaces/${encodeURIComponent(name)}/pods`, options(config))
export const getWorkspaceMonitoring = config => api.get('/monitoring/workspace', options(config))

const admin = '/admin/monitoring'
const workspace = '/monitoring/workspace'
const encode = encodeURIComponent
export const getComponents = config => api.get(admin + '/components', options(config))
export const getTargets = config => api.get(admin + '/prometheus/targets', options(config))
export const getDisks = config => api.get(admin + '/cluster/disks', options(config))

export function getTrend(scope, name, range, signal) {
  const paths = {
    cluster: admin + '/cluster',
    node: admin + '/nodes/' + encode(name),
    workspace,
    pod: workspace + '/pods/' + encode(name)
  }
  return api.get(paths[scope] + '/metrics', options({ params: { range }, signal }))
}

export function getEvents(target, signal) {
  if (target.node) return api.get(admin + '/nodes/' + encode(target.node) + '/events', options({ signal }))
  return api.get(podPath(target) + '/events', options({ signal }))
}

function podPath(target) {
  if (target.component) return admin + '/components/' + encode(target.name)
  if (target.admin) return admin + '/pods/' + encode(target.namespace) + '/' + encode(target.name)
  return workspace + '/pods/' + encode(target.name)
}

export function getLogs(target, container, tail_lines, signal) {
  return api.get(podPath(target) + '/logs', options({ params: { container, tail_lines }, signal }))
}
