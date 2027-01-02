const workspace = { title: '工作空间', items: [
  { to: '/', label: '总览', icon: 'overview' },
  { to: '/instances', label: '我的实例', icon: 'instances' },
  { to: '/workspace/monitoring', label: '资源监控', icon: 'monitoring' },
] }
const intelligence = { title: '智能能力', items: [
  { to: '/agent', label: 'AI 助手', icon: 'agent' },
  { to: '/knowledge', label: '知识库', icon: 'knowledge' },
  { to: '/model-services', label: '模型服务', icon: 'agent' },
] }
const administration = { title: '平台管理', items: [
  { to: '/admin/monitoring', label: '集群监控', icon: 'cluster' },
  { to: '/admin/workloads', label: '工作负载监控', icon: 'instances' },
  { to: '/admin/controllers', label: '控制器配置', icon: 'cluster' },
  { to: '/admin/users', label: '用户管理', icon: 'users' },
  { to: '/admin/images', label: '镜像管理', icon: 'images' },
  { to: '/admin/agent', label: '助手监控', icon: 'agent' },
  { to: '/admin/logs', label: '日志中心', icon: 'agent' },
  { to: '/admin/evaluation', label: 'Agent 评测', icon: 'agent' },
  { to: '/admin/tools', label: '工具管理', icon: 'agent' },
] }
const personalMonitoring = { to: '/agent/monitoring', label: '助手监控', icon: 'agent' }
export const navigationFor = admin => admin
  ? [workspace, intelligence, administration]
  : [workspace, { ...intelligence, items: [...intelligence.items, personalMonitoring] }]
export const pageTitle = path => [...workspace.items, ...intelligence.items, personalMonitoring, ...administration.items]
  .find(item => item.to === path)?.label || '控制台'
