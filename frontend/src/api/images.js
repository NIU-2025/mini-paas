import api from './client'
export const getAvailableImages = () => api.get('/images')
export const getAdminImages = () => api.get('/admin/images')
export const getImageSizes = (image_refs, signal) => api.post('/admin/images/sizes', { image_refs }, { signal })
export const createImage = data => api.post('/admin/images', data)
export const updateImage = (id, data) => api.patch(`/admin/images/${id}`, data)
export const getRegistryImages = () => api.get('/admin/registry/images')
export const importRegistryImages = items => api.post('/admin/registry/images/import', { items })
