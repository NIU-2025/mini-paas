const workspace = { title: '工作空间', items: [
  { to: '/', label: '总览', icon: 'overview' },
  { to: '/instances', label: '我的实例', icon: 'instances' },
  { to: '/workspace/monitoring', label: '资源监控', icon: 'monitoring' },
  { to: '/agent', label: 'AI 助手', icon: 'agent' },
  { to: '/knowledge', label: '知识库', icon: 'knowledge' },
] }
const administration = { title: '平台管理', items: [
  { to: '/admin/monitoring', label: '集群监控', icon: 'cluster' },
  { to: '/admin/users', label: '用户管理', icon: 'users' },
  { to: '/admin/images', label: '镜像管理', icon: 'images' },
  { to: '/admin/agent', label: '助手监控', icon: 'agent' },
] }
const personal = { ...workspace, items: [...workspace.items, { to: '/agent/monitoring', label: '助手监控', icon: 'agent' }] }
export const navigationFor = admin => admin ? [workspace, administration] : [personal]
export const pageTitle = path => [...personal.items, ...administration.items].find(item => item.to === path)?.label || '控制台'
