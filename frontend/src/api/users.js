import api from './client'
export const getCurrentUser = () => api.get('/users/me')
export const getUsers = (page, pageSize) => api.get('/admin/users', { params: { page, page_size: pageSize } })
export const updateStatus = (id, status) => api.patch(`/admin/users/${id}/status`, { status })
export const updateRoles = (id, roles) => api.put(`/admin/users/${id}/roles`, { roles })
export const retryNamespace = id => api.post(`/admin/users/${id}/namespace/retry`)
