import api from './client'
export const checkReady = () => api.get('/health/ready')
export const checkLive = () => api.get('/health/live')
