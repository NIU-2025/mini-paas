import api from './client'
export const login = data => api.post('/auth/login', data)
export const register = data => api.post('/auth/register', data)
export const registrationCode = email => api.post('/auth/registration-codes', { email })
export const resetCode = email => api.post('/auth/password-reset-codes', { email })
export const resetPassword = data => api.post('/auth/password-reset', data)
