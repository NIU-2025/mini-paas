<script setup>
import { computed, onMounted, onUnmounted, reactive, ref } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { createImage, getAdminImages, getImageSizes, updateImage, getRegistryImages, importRegistryImages } from '../../api/images'
import { formatImageSize, loadImageSizes } from '../../utils/imageSizes'
import ImageBuildTaskList from '../../components/image-build/ImageBuildTaskList.vue'
import { useMobileViewport } from '../../composables/useMobileViewport'

const rows = ref([]), loading = ref(false), failed = ref(false), dialog = ref(false), busy = ref(false), editId = ref(null)
const activeView = ref('registry'), search = ref(''), availability = ref('all')
const visibleRows = computed(() => rows.value.filter(row => {
  const keyword = search.value.trim().toLowerCase()
  return (!keyword || `${row.display_name} ${row.image_ref}`.toLowerCase().includes(keyword)) &&
    (availability.value === 'all' || row.is_active === (availability.value === 'active'))
}))
const built = ref(false)
const form = reactive({ display_name: '', image_ref: '', description: '', image_pull_policy: 'IfNotPresent', startup_command: '', startup_args: '', is_active: true, ssh_supported: false })
const registryDialog = ref(false), registryLoading = ref(false), registryRows = ref([]), selected = ref([])
const registryFailed = ref(false)
const sizeHint = '显示仓库中 Linux/amd64 版本的镜像层和配置文件总大小。无法获取时显示“—”。'
let listSizes, registrySizes
onUnmounted(() => { listSizes?.abort(); registrySizes?.abort() })
async function openRegistry() {
  registrySizes?.abort()
  const controller = new AbortController()
  registrySizes = controller
  registryDialog.value = true; registryLoading.value = true; registryFailed.value = false; selected.value = []; registryRows.value = []
  try {
    const { data } = await getRegistryImages()
    if (controller.signal.aborted) return
    registryRows.value = data.map(item => ({ ...item, display_name: item.repository.split('/').at(-1), description: '', ssh_supported: false, image_pull_policy: 'IfNotPresent' }))
    void loadImageSizes(registryRows.value, getImageSizes, controller.signal)
  } catch {
    if (!controller.signal.aborted) { registryFailed.value = true; ElMessage.error('无法读取私有仓库，请检查配置与网络') }
  } finally { if (!controller.signal.aborted) registryLoading.value = false }
}
async function importSelected() {
  busy.value = true
  try {
    const items = selected.value.map(({ repository, tag, display_name, description, ssh_supported, image_pull_policy }) => ({ repository, tag, display_name, description: description || null, ssh_supported, image_pull_policy }))
    const results = (await importRegistryImages(items)).data.results
    ElMessage.info(`已导入 ${results.filter(x => x.status === 'imported').length}，已存在或失败 ${results.filter(x => x.status !== 'imported').length}`)
    registryDialog.value = false; await load()
  } catch { ElMessage.error('导入失败，请重试') } finally { busy.value = false }
}
const mobile = useMobileViewport()
async function load() {
  listSizes?.abort()
  const controller = new AbortController()
  listSizes = controller
  loading.value = true
  try {
    const { data } = await getAdminImages()
    if (controller.signal.aborted) return
    rows.value = data
    failed.value = false
    void loadImageSizes(rows.value, getImageSizes, controller.signal)
  } catch { if (!controller.signal.aborted) failed.value = true }
  finally { if (!controller.signal.aborted) loading.value = false }
}
function open(row = null) {
  built.value = !!row?.build_fingerprint
  editId.value = row?.id ?? null
  Object.assign(form, { display_name: row?.display_name ?? '', image_ref: row?.image_ref ?? '', description: row?.description ?? '',
    image_pull_policy: row?.image_pull_policy ?? 'IfNotPresent', startup_command: row?.startup_command ? JSON.stringify(row.startup_command) : '',
    startup_args: row?.startup_args ? JSON.stringify(row.startup_args) : '', is_active: row?.is_active ?? true, ssh_supported: row?.ssh_supported ?? false })
  dialog.value = true
}
function parseArray(value) {
  if (!value.trim()) return null
  const parsed = JSON.parse(value)
  if (!Array.isArray(parsed) || parsed.some(item => typeof item !== 'string')) throw new Error('invalid array')
  return parsed
}
async function save() {
  if (!form.display_name.trim() || !form.image_ref.trim() || /\s/.test(form.image_ref)) return ElMessage.warning('请填写有效的镜像名称和地址')
  let command, args
  try { command = parseArray(form.startup_command); args = parseArray(form.startup_args) } catch { return ElMessage.warning('启动命令和参数必须是 JSON 字符串数组') }
  const payload = { display_name: form.display_name, image_ref: form.image_ref, description: form.description || null,
    image_pull_policy: form.image_pull_policy, startup_command: command, startup_args: args, is_active: form.is_active, ssh_supported: form.ssh_supported }
  busy.value = true
  try { if (editId.value === null) await createImage(payload); else await updateImage(editId.value, payload); dialog.value = false; ElMessage.success('已保存'); await load() }
  catch (error) { ElMessage.error(error.response?.status === 409 ? '镜像地址已存在' : '保存失败，请检查输入或重试') } finally { busy.value = false }
}
async function toggle(row) { try { await ElMessageBox.confirm(`确认${row.is_active ? '停用' : '启用'}镜像「${row.display_name}」？`, '确认操作', { type: 'warning' }); await updateImage(row.id, { is_active: !row.is_active }); await load() } catch (error) { if (error !== 'cancel' && error !== 'close') ElMessage.error('更新失败') } }
onMounted(load)
</script>
<template>
  <main>
    <div class="page-heading">
      <div>
        <h1>镜像管理</h1>
        <p>管理用户创建实例时可使用的容器镜像。</p>
      </div>
      <div class="page-actions">
        <el-button v-if="activeView === 'registry'" :loading="loading" @click="load">刷新镜像</el-button>
        <el-button v-if="activeView === 'registry'" @click="openRegistry">从私有仓库导入</el-button>
        <el-button v-if="activeView === 'registry'" type="primary" @click="open()">＋ 新增镜像</el-button>
      </div>
    </div>
    <el-alert v-if="failed" :title="rows.length ? '镜像列表刷新失败，当前显示上次获取的数据' : '镜像列表加载失败，请点击刷新重试'" type="error" :closable="false" class="notice" />
    <div class="image-workspace">
      <el-tabs v-model="activeView" class="workspace-tabs">
        <el-tab-pane label="镜像仓库" name="registry" />
        <el-tab-pane label="构建任务" name="builds" />
      </el-tabs>
    <section v-show="activeView === 'registry'" class="table-surface">
      <div class="table-heading">
        <div>
          <h2>镜像列表</h2>
          <p>配置镜像地址、启动方式及可用状态</p>
        </div>
        <span>{{ failed ? '数据暂不可用' : `${visibleRows.length} / ${rows.length} 个镜像` }}</span>
      </div>
      <div class="image-filters"><el-input v-model="search" clearable placeholder="搜索名称或镜像地址" aria-label="搜索镜像" /><el-select v-model="availability" aria-label="筛选镜像状态"><el-option label="全部状态" value="all" /><el-option label="已启用" value="active" /><el-option label="已停用" value="inactive" /></el-select></div>
      <el-table v-loading="loading" :data="visibleRows" :empty-text="failed ? '镜像列表加载失败，请刷新重试' : rows.length ? '没有符合筛选条件的镜像' : '暂无镜像'">
        <el-table-column prop="display_name" label="名称" min-width="130" />
        <el-table-column prop="image_ref" label="镜像地址" min-width="200" />
        <el-table-column label="镜像大小" width="120" align="right">
          <template #header><el-tooltip :content="sizeHint"><span>镜像大小 ⓘ</span></el-tooltip></template>
          <template #default="{row}">{{ row.size_bytes === undefined ? '读取中…' : formatImageSize(row.size_bytes) }}</template>
        </el-table-column>
        <el-table-column prop="description" label="说明" min-width="180" />
        <el-table-column prop="image_pull_policy" label="拉取策略" min-width="130" />
        <el-table-column label="SSH" width="90"><template #default="{row}">{{ row.ssh_supported ? '支持' : '不支持' }}</template></el-table-column>
        <el-table-column label="状态" width="90">
          <template #default="{row}">
            <el-tag :type="row.is_active ? 'success' : 'info'" size="small" effect="light">{{ row.is_active ? '启用' : '停用' }}</el-tag>
          </template>
        </el-table-column>
        <el-table-column label="操作" width="150" :fixed="mobile ? false : 'right'">
          <template #default="{row}">
            <div class="table-actions">
              <el-button link type="primary" @click="open(row)">编辑</el-button>
              <el-button link @click="toggle(row)">{{ row.is_active ? '停用' : '启用' }}</el-button>
            </div>
          </template>
        </el-table-column>
      </el-table>
    </section>
    <div v-show="activeView === 'builds'"><ImageBuildTaskList @registered="load" /></div>
    </div>
    <el-dialog v-model="dialog" :title="editId === null ? '新增镜像' : '编辑镜像'" width="min(600px, 95vw)" :show-close="!busy" :close-on-click-modal="!busy" :close-on-press-escape="!busy">
      <el-form label-position="top">
        <h3 class="form-heading">基本信息</h3>
        <el-form-item label="显示名称">
          <el-input v-model="form.display_name" maxlength="100" />
        </el-form-item>
        <el-form-item label="镜像地址">
          <el-input v-model="form.image_ref" :disabled="built" maxlength="512" />
        </el-form-item>
        <el-form-item label="描述">
          <el-input v-model="form.description" maxlength="500" />
        </el-form-item>
        <h3 class="form-heading">运行配置</h3><p class="form-hint">启动命令和参数使用 JSON 字符串数组；留空沿用镜像默认配置。</p>
        <el-form-item label="拉取策略">
          <el-select v-model="form.image_pull_policy">
            <el-option v-for="p in ['Always', 'IfNotPresent', 'Never']" :key="p" :label="p" :value="p" />
          </el-select>
        </el-form-item>
        <el-form-item label="启动命令（可选 JSON 字符串数组）">
          <el-input v-model="form.startup_command" :disabled="built" type="textarea" placeholder='["/bin/sh", "-c"]' />
        </el-form-item>
        <el-form-item label="启动参数（可选 JSON 字符串数组）">
          <el-input v-model="form.startup_args" :disabled="built" type="textarea" />
        </el-form-item>
        <el-form-item label="启用">
          <el-switch v-model="form.is_active" />
        </el-form-item>
        <el-form-item label="支持 SSH"><el-switch v-model="form.ssh_supported" :disabled="built" /></el-form-item>
      </el-form>
      <template #footer>
        <el-button :disabled="busy" @click="dialog = false">取消</el-button>
        <el-button type="primary" :loading="busy" @click="save">保存</el-button>
      </template>
    </el-dialog>
    <el-dialog v-model="registryDialog" title="从私有仓库导入" width="min(1100px, 95vw)" :show-close="!busy" :close-on-click-modal="!busy" :close-on-press-escape="!busy" @close="registrySizes?.abort()">
      <p class="form-hint">选择需要导入的镜像，并确认名称、SSH 支持与拉取策略。</p>
      <el-alert v-if="registryFailed" title="无法读取私有仓库，请检查配置与网络" type="warning" :closable="false"><el-button text @click="openRegistry">重试</el-button></el-alert>
      <el-table v-loading="registryLoading" :data="registryRows" :empty-text="registryFailed ? '私有仓库暂不可用' : '暂无可导入镜像'" @selection-change="selected = $event">
        <el-table-column type="selection" width="45" />
        <el-table-column prop="image_ref" label="镜像地址" min-width="220" />
        <el-table-column label="镜像大小" width="120" align="right">
          <template #header><el-tooltip :content="sizeHint"><span>镜像大小 ⓘ</span></el-tooltip></template>
          <template #default="{row}">{{ row.size_bytes === undefined ? '读取中…' : formatImageSize(row.size_bytes) }}</template>
        </el-table-column>
        <el-table-column label="显示名称" min-width="160"><template #default="{row}"><el-input v-model="row.display_name" /></template></el-table-column>
        <el-table-column label="描述" min-width="160"><template #default="{row}"><el-input v-model="row.description" /></template></el-table-column>
        <el-table-column label="SSH" width="80"><template #default="{row}"><el-switch v-model="row.ssh_supported" /></template></el-table-column>
        <el-table-column label="拉取策略" width="160"><template #default="{row}"><el-select v-model="row.image_pull_policy"><el-option v-for="p in ['Always', 'IfNotPresent', 'Never']" :key="p" :value="p" :label="p" /></el-select></template></el-table-column>
      </el-table>
      <template #footer><el-button :disabled="busy" @click="registryDialog = false">取消</el-button><el-button type="primary" :disabled="!selected.length" :loading="busy" @click="importSelected">导入</el-button></template>
    </el-dialog>
  </main>
</template>
<style scoped>
.form-heading { margin:20px 0 14px; padding-top:14px; border-top:1px solid var(--border); font-size:14px; }
.form-hint { color:var(--text-secondary); font-size:12px; line-height:1.6; }
.workspace-tabs { margin-bottom:12px; }
.image-filters { display:flex; gap:12px; padding:0 20px 16px; }
.image-filters .el-input { max-width:300px; }
.image-filters .el-select { width:150px; }
@media(max-width:600px) { .image-filters { flex-wrap:wrap; } .image-filters .el-input, .image-filters .el-select { max-width:none; width:100%; } }
.el-select {
  width: 100%;
}
</style>
