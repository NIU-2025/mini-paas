import axios from 'axios'
import { ElMessage } from 'element-plus'

const api = axios.create({ baseURL: '/api', timeout: 15000 })
api.interceptors.request.use(config => {
  const token = sessionStorage.getItem('mini-paas-token')
  if (token) config.headers.Authorization = `Bearer ${token}`
  return config
})
api.interceptors.response.use(response => response, error => {
  const status = error.response?.status
  if (status === 401 && sessionStorage.getItem('mini-paas-token')) {
    sessionStorage.removeItem('mini-paas-token')
    window.dispatchEvent(new Event('mini-paas-auth-expired'))
  } else if (status === 403) ElMessage.error('没有权限执行此操作')
  return Promise.reject(error)
})
export default api
