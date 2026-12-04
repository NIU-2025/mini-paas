<script setup>
import { onMounted, ref } from 'vue'
import { checkLive, checkReady } from '../api/health'
import { useUserStore } from '../stores/user'
import { useRouter } from 'vue-router'
import { getMyResourceQuota } from '../api/resourceQuotas'
import ResourceQuota from '../components/ResourceQuota.vue'
const user = useUserStore(), router = useRouter()
const backend = ref('检查中')
const database = ref('检查中')
const api = ref('检查中')
const quota = ref(null), quotaError = ref(false)
async function loadQuota() { try { quota.value = (await getMyResourceQuota()).data; quotaError.value = false } catch { quotaError.value = true } }
onMounted(async () => {
  loadQuota()
  try { await checkLive(); backend.value = '正常' } catch { backend.value = '不可用' }
  try { await checkReady(); database.value = '已连接'; api.value = '成功' } catch { database.value = '不可用或无法确认'; api.value = '失败' }
})
function logout() { user.logout(); router.push('/login') }
</script>
<template><main><h1>Mini-PaaS</h1><el-card><h2>当前用户</h2><p>用户名：{{ user.user?.username }}</p><p>邮箱：{{ user.user?.email }}</p><p>角色：{{ user.roles.join('、') }}</p><p>Namespace：{{ user.namespaceName }}</p><p>工作空间状态：{{ user.namespaceStatus }}</p><el-alert v-if="user.namespaceStatus !== 'ready'" :title="user.namespaceStatus === 'failed' ? '工作空间初始化失败，请联系管理员' : '工作空间正在初始化'" type="warning" :closable="false" /><p><router-link v-if="user.hasRole('admin')" to="/admin/users">用户管理</router-link>　<router-link v-if="user.hasRole('admin')" to="/admin/images">镜像管理</router-link>　<router-link v-if="user.hasRole('admin')" to="/admin/monitoring">集群监控</router-link>　<router-link to="/workspace/monitoring">我的工作空间</router-link>　<router-link to="/instances">我的实例</router-link>　<el-button @click="logout">退出登录</el-button></p></el-card><el-card class="health"><h2>我的资源配额</h2><ResourceQuota v-if="quota" :quota="quota" /><el-alert v-if="quotaError" title="配额加载失败，请刷新重试" type="error" :closable="false" /><el-button @click="loadQuota">刷新配额</el-button></el-card><el-card class="health"><h2>服务状态</h2><p>Frontend Status：正常</p><p>Backend Status：{{ backend }}</p><p>Database Status：{{ database }}</p><p>API Health Check：{{ api }}</p></el-card></main></template>
<style scoped>main { max-width: 640px; margin: 48px auto; padding: 0 20px; font-family: sans-serif; } .health{margin-top:20px} h2{font-size:20px}</style>
