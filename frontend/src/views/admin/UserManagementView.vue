<script setup>
import { computed, onMounted, onUnmounted, reactive, ref } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { getUsers, retryNamespace, updateRoles, updateStatus } from '../../api/users'
import { getUserResourceQuota, updateUserResourceQuota } from '../../api/resourceQuotas'
import ResourceQuota from '../../components/ResourceQuota.vue'
import { useMobileViewport } from '../../composables/useMobileViewport'
import { readPagedSnapshot } from '../../utils/pagedSnapshot'

const rows = ref([]), page = ref(1), pageSize = ref(20), total = ref(0), loading = ref(false), failed = ref(false)
const loaded = ref(false)
const filter = reactive({ text: '', role: '', status: '' }), applied = ref(null), snapshot = ref([])
const filtered = computed(() => applied.value ? snapshot.value.filter(row => {
  const keyword = applied.value.text.toLowerCase()
  return (!keyword || `${row.username || ''} ${row.email || ''}`.toLowerCase().includes(keyword)) &&
    (!applied.value.role || row.roles?.includes(applied.value.role)) && (!applied.value.status || row.status === applied.value.status)
}) : [])
const visibleRows = computed(() => applied.value ? filtered.value.slice((page.value - 1) * pageSize.value, page.value * pageSize.value) : rows.value)
const visibleTotal = computed(() => applied.value ? filtered.value.length : total.value)
let loadRevision = 0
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
  const revision = ++loadRevision
  loading.value = true
  try {
    if (applied.value) {
      const all = await readPagedSnapshot(async p => (await getUsers(p, 100)).data, 100, () => revision === loadRevision)
      if (!all || revision !== loadRevision) return
      snapshot.value = all; total.value = all.length
      page.value = Math.min(page.value, Math.max(1, Math.ceil(filtered.value.length / pageSize.value)))
    } else {
      const { data } = await getUsers(page.value, pageSize.value)
      if (revision !== loadRevision) return
      rows.value = data.items; total.value = data.total
    }
    failed.value = false; loaded.value = true
  } catch { if (revision === loadRevision) { failed.value = true; ElMessage.error('用户列表加载失败') } }
  finally { if (revision === loadRevision) loading.value = false }
}
function searchUsers() { applied.value = { text: filter.text.trim(), role: filter.role, status: filter.status }; page.value = 1; snapshot.value = []; load() }
function resetUsers() { Object.assign(filter, { text: '', role: '', status: '' }); applied.value = null; page.value = 1; load() }
function pageChanged() { if (!applied.value) load() }
async function setStatus(row) {
  const status = row.status === 'active' ? 'disabled' : 'active'
  try { await ElMessageBox.confirm(`确认${status === 'disabled' ? '禁用' : '启用'}用户 ${row.username}？`, '确认操作'); await updateStatus(row.id, status); ElMessage.success('状态已更新'); await load() }
  catch (error) { if (error !== 'cancel' && error !== 'close') ElMessage.error('更新失败') }
}
async function setRoles(row, roles) {
  if (!roles.length) { ElMessage.warning('至少选择一个角色'); await load(); return }
  try { await ElMessageBox.confirm(`确认修改用户 ${row.username} 的角色？`, '确认操作', { type: 'warning' }); await updateRoles(row.id, roles); ElMessage.success('角色已更新'); await load() } catch (error) { if (error !== 'cancel' && error !== 'close') ElMessage.error('角色更新失败'); await load() }
}
async function retry(row) { try { await retryNamespace(row.id); ElMessage.success('已执行重试'); await load() } catch { ElMessage.error('重试失败') } }
onMounted(load)
onUnmounted(() => { loadRevision++ })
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
    <section class="users-intro surface-panel"><div><span>平台账户</span><strong>{{ failed ? '不可用' : !loaded ? '加载中' : total }}</strong></div><p>账号状态决定登录权限；工作空间状态和资源配额分别在列表中管理。</p></section>
    <section class="table-surface">
      <div class="table-heading">
        <div>
          <h2>用户列表</h2>
          <p>查看平台用户及工作空间信息</p>
        </div>
        <span>{{ failed ? '数据暂不可用' : applied ? `筛选结果 ${visibleTotal} 位` : loaded ? `共 ${total} 位用户` : '加载中' }}</span>
      </div>
      <div class="user-filters"><el-input v-model="filter.text" clearable placeholder="用户名或邮箱" aria-label="搜索用户名或邮箱" @keyup.enter="searchUsers"/><el-select v-model="filter.role" clearable placeholder="全部角色"><el-option label="管理员" value="admin"/><el-option label="普通用户" value="user"/></el-select><el-select v-model="filter.status" clearable placeholder="全部账号状态"><el-option label="启用" value="active"/><el-option label="禁用" value="disabled"/></el-select><el-button type="primary" :loading="loading && !!applied" @click="searchUsers">筛选全部用户</el-button><el-button v-if="applied" @click="resetUsers">重置</el-button></div>
      <p v-if="applied" class="filter-note">筛选基于本次读取的全部用户快照；点击刷新可更新。</p>
      <el-table v-loading="loading" :data="visibleRows" style="width:100%" :empty-text="failed ? '用户列表加载失败，请刷新重试' : applied ? '没有符合条件的用户' : '暂无用户'">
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
            <div class="table-actions">
              <el-button link type="primary" @click="openQuota(row)">资源配额</el-button>
              <el-button link type="primary" @click="setStatus(row)">{{ row.status === 'active' ? '禁用' : '启用' }}</el-button>
              <el-button v-if="row.namespace_status === 'failed'" link type="primary" @click="retry(row)">重试</el-button>
            </div>
          </template>
        </el-table-column>
      </el-table>
      <div class="table-pagination">
        <el-pagination v-model:current-page="page" :page-size="pageSize" :total="visibleTotal" :layout="mobile ? 'prev, pager, next' : 'total, prev, pager, next'" :pager-count="5" @current-change="pageChanged" />
      </div>
    </section>
    <el-dialog v-model="quotaDialog" :title="`资源配额：${quotaUser?.username || ''}`" width="min(600px, 95vw)" :show-close="!quotaSaving" :close-on-click-modal="!quotaSaving" :close-on-press-escape="!quotaSaving">
      <div v-loading="quotaLoading">
        <template v-if="quota">
          <div class="dialog-intro"><strong>配额与预留</strong><p>调整总配额后将同步到工作空间；新配额不能低于已预留资源。</p></div>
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
        <el-button :disabled="quotaSaving" :loading="quotaLoading" @click="loadQuota">刷新</el-button>
        <el-button type="primary" :disabled="!quota || quotaLoading" :loading="quotaSaving" @click="saveQuota">保存</el-button>
      </template>
    </el-dialog>
  </main>
</template>
<style scoped>
.users-intro { display:flex; align-items:center; gap:24px; padding:18px 20px; margin-bottom:16px; }
.users-intro div { min-width:120px; }
.users-intro span,.users-intro strong { display:block; }
.users-intro span,.users-intro p { color:var(--text-secondary); font-size:13px; }
.users-intro strong { margin-top:5px; font-size:23px; }
.users-intro p { margin:0; }
.user-filters { display:flex; flex-wrap:wrap; gap:10px; padding:0 20px 12px; }
.user-filters .el-input { width:220px; }
.user-filters .el-select { width:150px; }
.filter-note { margin:0 20px 14px; color:var(--text-secondary); font-size:12px; }
.dialog-intro { padding:14px; border:1px solid var(--border); border-radius:10px; background:var(--surface-muted); }
.dialog-intro p { margin:6px 0 0; color:var(--text-secondary); font-size:12px; line-height:1.6; }
@media(max-width:600px) { .users-intro { align-items:flex-start; flex-direction:column; gap:10px; } }
@media(max-width:600px) { .user-filters .el-input, .user-filters .el-select { width:100%; } }
</style>
