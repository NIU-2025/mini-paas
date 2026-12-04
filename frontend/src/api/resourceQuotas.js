import api from './client'

export const getMyResourceQuota = () => api.get('/users/me/resource-quota')
export const getUserResourceQuota = id => api.get(`/admin/users/${id}/resource-quota`)
export const updateUserResourceQuota = (id, data) => api.patch(`/admin/users/${id}/resource-quota`, data)
