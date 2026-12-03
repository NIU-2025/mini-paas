import axios from 'axios'
const api = axios.create({ baseURL: '/api', timeout: 10000 })
export const checkReady = () => api.get('/health/ready')
export const checkLive = () => api.get('/health/live')
