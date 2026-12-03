<script setup>
import { onMounted, ref } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { getUsers, retryNamespace, updateRoles, updateStatus } from '../../api/users'

const rows = ref([]), page = ref(1), pageSize = ref(20), total = ref(0), loading = ref(false)
async function load() {
  loading.value = true
  try { const { data } = await getUsers(page.value, pageSize.value); rows.value = data.items; total.value = data.total }
  catch { ElMessage.error('用户列表加载失败') } finally { loading.value = false }
}
async function setStatus(row) {
  const status = row.status === 'active' ? 'disabled' : 'active'
  try { await ElMessageBox.confirm(`确认${status === 'disabled' ? '禁用' : '启用'}用户 ${row.username}？`, '确认操作'); await updateStatus(row.id, status); ElMessage.success('状态已更新'); await load() }
  catch (error) { if (error !== 'cancel' && error !== 'close') ElMessage.error('更新失败') }
}
async function setRoles(row, roles) {
  if (!roles.length) return ElMessage.warning('至少选择一个角色')
  try { await updateRoles(row.id, roles); ElMessage.success('角色已更新'); await load() } catch { ElMessage.error('角色更新失败'); await load() }
}
async function retry(row) { try { await retryNamespace(row.id); ElMessage.success('已执行重试'); await load() } catch { ElMessage.error('重试失败') } }
onMounted(load)
</script>
<template><main><p><router-link to="/">返回首页</router-link></p><h1>用户管理</h1><el-card><el-table v-loading="loading" :data="rows" style="width:100%"><el-table-column prop="username" label="用户名" min-width="130" /><el-table-column prop="email" label="邮箱" min-width="190" /><el-table-column label="角色" min-width="180"><template #default="{ row }"><el-select :model-value="row.roles" multiple @change="roles => setRoles(row, roles)"><el-option label="管理员" value="admin" /><el-option label="普通用户" value="user" /></el-select></template></el-table-column><el-table-column prop="status" label="状态" width="100" /><el-table-column prop="namespace_name" label="Namespace" min-width="140" /><el-table-column prop="namespace_status" label="工作空间状态" min-width="140" /><el-table-column prop="created_at" label="创建时间 (UTC)" min-width="180" /><el-table-column label="操作" min-width="160"><template #default="{ row }"><el-button link type="primary" @click="setStatus(row)">{{ row.status === 'active' ? '禁用' : '启用' }}</el-button><el-button v-if="row.namespace_status === 'failed'" link type="primary" @click="retry(row)">重试</el-button></template></el-table-column></el-table><el-pagination v-model:current-page="page" :page-size="pageSize" :total="total" layout="total, prev, pager, next" @current-change="load" /></el-card></main></template>
<style scoped>main{max-width:1400px;margin:40px auto;padding:0 20px} .el-pagination{margin-top:20px}</style>
