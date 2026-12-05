<script setup>
import { onMounted, reactive, ref } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { getUsers, retryNamespace, updateRoles, updateStatus } from '../../api/users'
import { getUserResourceQuota, updateUserResourceQuota } from '../../api/resourceQuotas'
import ResourceQuota from '../../components/ResourceQuota.vue'
import { useMobileViewport } from '../../composables/useMobileViewport'

const rows = ref([]), page = ref(1), pageSize = ref(20), total = ref(0), loading = ref(false), failed = ref(false)
const quotaDialog = ref(false), quotaUser = ref(null), quota = ref(null), quotaLoading = ref(false), quotaSaving = ref(false)
const quotaForm = reactive({ cpu_quota_millicores: null, memory_quota_mib: null, storage_quota_gib: null })
const mobile = useMobileViewport()
async function loadQuota() {
  quotaLoading.value = true
  try {
    quota.value = (await getUserResourceQuota(quotaUser.value.id)).data
    Object.assign(quotaForm, { cpu_quota_millicores: quota.value.cpu.quota_millicores, memory_quota_mib: quota.value.memory.quota_mib, storage_quota_gib: quota.value.storage.quota_gib })
  } catch { quota.value = null; ElMessage.error('配额加载失败，请重试') } finally { quotaLoading.value = false }
}
async function openQuota(row) { quotaUser.value = row; quota.value = null; quotaDialog.value = true; await loadQuota() }
async function saveQuota() {
  if (!Object.values(quotaForm).every(n => Number.isInteger(n) && n > 0 && n <= 4294967295)) return ElMessage.warning('配额必须是有效的正整数')
  quotaSaving.value = true
  try { await updateUserResourceQuota(quotaUser.value.id, { ...quotaForm }); ElMessage.success('配额已保存，等待同步'); await loadQuota() }
  catch (e) { ElMessage.error(e.response?.data?.detail?.code === 'resource_quota_below_allocated' ? '新配额不能低于当前已预留资源' : '配额保存失败，请稍后重试') }
  finally { quotaSaving.value = false }
}
async function load() {
  loading.value = true
  try { const { data } = await getUsers(page.value, pageSize.value); rows.value = data.items; total.value = data.total; failed.value = false }
  catch { failed.value = true; ElMessage.error('用户列表加载失败') } finally { loading.value = false }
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
<template>
  <main>
    <div class="page-heading">
      <div>
        <h1>用户管理</h1>
        <p>管理用户状态、角色和工作空间资源配额。</p>
      </div>
      <div class="page-actions">
        <el-button :loading="loading" @click="load">刷新</el-button>
      </div>
    </div>
    <el-alert v-if="failed" title="用户列表加载失败，请刷新重试" type="error" :closable="false" class="notice" />
    <section class="table-surface">
      <div class="table-heading">
        <div>
          <h2>用户列表</h2>
          <p>查看平台用户及工作空间信息</p>
        </div>
        <span>{{ failed && !rows.length ? '暂不可用' : `共 ${total} 位用户` }}</span>
      </div>
      <el-table v-loading="loading" :data="rows" style="width:100%" :empty-text="failed ? '用户列表加载失败，请刷新重试' : '暂无用户'">
        <el-table-column prop="username" label="用户名" min-width="130" />
        <el-table-column prop="email" label="邮箱" min-width="190" />
        <el-table-column label="角色" min-width="180">
          <template #default="{ row }">
            <el-select :model-value="row.roles" multiple @change="roles => setRoles(row, roles)">
              <el-option label="管理员" value="admin" />
              <el-option label="普通用户" value="user" />
            </el-select>
          </template>
        </el-table-column>
        <el-table-column label="状态" width="100">
          <template #default="{row}">
            <el-tag :type="row.status === 'active' ? 'success' : 'info'" effect="light" size="small">{{ row.status === 'active' ? '启用' : row.status === 'disabled' ? '禁用' : row.status }}</el-tag>
          </template>
        </el-table-column>
        <el-table-column prop="namespace_name" label="Namespace" min-width="140" />
        <el-table-column prop="namespace_status" label="工作空间状态" min-width="140" />
        <el-table-column prop="created_at" label="创建时间 (UTC)" min-width="180" />
        <el-table-column label="操作" min-width="220" :fixed="mobile ? false : 'right'">
          <template #default="{ row }">
            <el-button link type="primary" @click="openQuota(row)">资源配额</el-button>
            <el-button link type="primary" @click="setStatus(row)">{{ row.status === 'active' ? '禁用' : '启用' }}</el-button>
            <el-button v-if="row.namespace_status === 'failed'" link type="primary" @click="retry(row)">重试</el-button>
          </template>
        </el-table-column>
      </el-table>
      <div class="table-pagination">
        <el-pagination v-model:current-page="page" :page-size="pageSize" :total="total" :layout="mobile ? 'prev, pager, next' : 'total, prev, pager, next'" :pager-count="5" @current-change="load" />
      </div>
    </section>
    <el-dialog v-model="quotaDialog" :title="`资源配额：${quotaUser?.username || ''}`" width="min(600px, 95vw)">
      <div v-loading="quotaLoading">
        <template v-if="quota">
          <ResourceQuota :quota="quota" />
          <p>配额版本：{{ quota.quota_version }}；已同步版本：{{ quota.k8s_synced_version ?? '无' }}；同步错误：{{ quota.k8s_sync_error_code || '无' }}</p>
          <el-form label-position="top">
            <el-form-item label="CPU 配额（m）">
              <el-input v-model.number="quotaForm.cpu_quota_millicores" type="number" min="1" step="1" />
            </el-form-item>
            <el-form-item label="内存配额（Mi）">
              <el-input v-model.number="quotaForm.memory_quota_mib" type="number" min="1" step="1" />
            </el-form-item>
            <el-form-item label="存储配额（Gi）">
              <el-input v-model.number="quotaForm.storage_quota_gib" type="number" min="1" step="1" />
            </el-form-item>
          </el-form>
        </template>
      </div>
      <template #footer>
        <el-button :loading="quotaLoading" @click="loadQuota">刷新</el-button>
        <el-button type="primary" :disabled="!quota || quotaLoading" :loading="quotaSaving" @click="saveQuota">保存</el-button>
      </template>
    </el-dialog>
  </main>
</template>
<style scoped>
.table-pagination {
  padding: 18px 24px;
  overflow: auto;
}
</style>
