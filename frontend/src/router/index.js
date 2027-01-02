import { createRouter, createWebHistory } from 'vue-router'
import { ElMessage } from 'element-plus'
import { useUserStore } from '../stores/user'
import HomeView from '../views/HomeView.vue'
import LoginView from '../views/LoginView.vue'
import RegisterView from '../views/RegisterView.vue'
import ForgotPasswordView from '../views/ForgotPasswordView.vue'
import UserManagementView from '../views/admin/UserManagementView.vue'
import ClusterMonitoringView from '../views/admin/ClusterMonitoringView.vue'
import WorkspaceMonitoringView from '../views/workspace/WorkspaceMonitoringView.vue'
import InstanceListView from '../views/instances/InstanceListView.vue'
import ImageManagementView from '../views/admin/ImageManagementView.vue'
import AgentView from '../views/AgentView.vue'
import AgentMonitoringView from '../views/admin/AgentMonitoringView.vue'

const router = createRouter({ history: createWebHistory(), routes: [
  { path: '/', component: HomeView, meta: { auth: true } },
  { path: '/login', component: LoginView },
  { path: '/register', component: RegisterView },
  { path: '/forgot-password', component: ForgotPasswordView },
  { path: '/admin/users', component: UserManagementView, meta: { auth: true, admin: true } },
  { path: '/admin/monitoring', component: ClusterMonitoringView, meta: { auth: true, admin: true } },
  { path: '/admin/workloads', component: () => import('../views/admin/WorkloadMonitorView.vue'), meta: { auth: true, admin: true } },
  { path: '/admin/controllers', component: () => import('../views/admin/ControllerConfigView.vue'), meta: { auth: true, admin: true } },
  { path: '/workspace/monitoring', component: WorkspaceMonitoringView, meta: { auth: true } },
  { path: '/instances', component: InstanceListView, meta: { auth: true } },
  { path: '/admin/images', component: ImageManagementView, meta: { auth: true, admin: true } },
  { path: '/agent', component: AgentView, meta: { auth: true, viewportLayout: true, fullBleed: true } },
  { path: '/agent/monitoring', component: AgentMonitoringView, meta: { auth: true } },
  { path: '/knowledge', component: () => import('../views/KnowledgeView.vue'), meta: { auth: true } },
  { path: '/model-services', component: () => import('../views/ModelServicesView.vue'), meta: { auth: true, viewportLayout: true } },
  { path: '/admin/logs', component: () => import('../views/admin/LogCenter.vue'), meta:{ auth:true, admin:true } },
  { path: '/admin/agent', component: AgentMonitoringView, meta: { auth: true, admin: true } },
  { path: '/admin/evaluation', component: () => import('../views/admin/Evaluation.vue'), meta: { auth: true, admin: true } },
  { path: '/admin/tools', component: () => import('../views/admin/ToolManagementView.vue'), meta: { auth: true, admin: true } },
] })

router.beforeEach(async to => {
  const user = useUserStore()
  if (user.accessToken && !user.user) {
    try { await user.fetchCurrentUser() } catch (error) {
      if (error.response?.status === 401) user.logout()
      else { ElMessage.error('无法连接服务器，请稍后重试'); if (to.meta.auth) return '/login' }
    }
  }
  if (to.meta.auth && !user.isAuthenticated) return '/login'
  if (to.meta.admin && !user.hasRole('admin')) { ElMessage.error('没有权限访问'); return '/' }
  if (user.isAuthenticated && ['/login', '/register'].includes(to.path)) return '/'
})
window.addEventListener('mini-paas-auth-expired', () => { useUserStore().logout(); router.replace('/login') })
export default router
