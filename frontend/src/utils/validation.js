const reserved = new Set(['default', 'kube-system', 'kube-public', 'kube-node-lease', 'niu-service', 'local-path-storage'])
export const validUsername = value => value.length >= 1 && value.length <= 63 && /^[a-z0-9](?:[-a-z0-9]*[a-z0-9])?$/.test(value) && !reserved.has(value)
export const validPassword = value => value.length >= 8 && value.length <= 128 && value.trim().length > 0
export const validCode = value => /^\d{6}$/.test(value)
export const validEmail = value => /^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(value) && value.length <= 255
