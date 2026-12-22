<script setup>
import { computed, onMounted, onUnmounted, ref } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import * as builds from '../../api/imageBuilds'
import { buildFailureMessage, buildRequestIssue } from '../../utils/imageBuilds'
import ImageBuildPreview from './ImageBuildPreview.vue'
import ImageBuildForm from './ImageBuildForm.vue'
import { readPagedSnapshot } from '../../utils/pagedSnapshot'

const emit = defineEmits(['registered'])
const config = ref(null), rows = ref([]), page = ref(1), failed = ref(false)
const configFailed = ref(false)
const statusFilter = ref(''), appliedStatus = ref(''), fetching = ref(false)
const filteredRows = computed(() => appliedStatus.value ? rows.value.filter(row => row.status === appliedStatus.value) : rows.value)
const visibleRows = computed(() => appliedStatus.value ? filteredRows.value.slice((page.value - 1) * 20, page.value * 20) : rows.value)
const formOpen = ref(false), selected = ref(null), log = ref(''), logError = ref(false), busy = ref(false)
const labels = { awaiting_approval: '待确认', queued: '排队中', building: '构建中', pushing: '推送中',
  scanning: '安全扫描', succeeded: '已登记', failed: '失败', cancelled: '已取消', rejected: '已拒绝', scan_blocked: '扫描阻断' }
const active = task => ['awaiting_approval','queued','building','pushing','scanning'].includes(task.status)
const asDate = s => new Date(s.endsWith('Z') ? s : s + 'Z')
const date = s => s ? asDate(s).toLocaleString('zh-CN', { hour12: false }) : '—'
const elapsed = task => !task.started_at ? '—' : Math.max(0, Math.round(((task.finished_at ? asDate(task.finished_at) : Date.now()) - asDate(task.started_at)) / 1000)) + ' 秒'
let timer, revision = 0, lastScan = 0, disposed = false

async function inspect(id) {
  const ticket = ++revision
  try {
    const [detail, output] = await Promise.allSettled([builds.detail(id), builds.logs(id)])
    if (ticket !== revision) return
    if (detail.status !== 'fulfilled') throw detail.reason
    selected.value = detail.value.data
    logError.value = output.status !== 'fulfilled'
    log.value = output.status === 'fulfilled' ? output.value.data.logs || '' : ''
  } catch { if (ticket === revision) ElMessage.error('无法加载构建详情') }
}
async function liveLogs() {
  const id = selected.value.id
  try {
    const { data } = await builds.logs(id, true)
    if (selected.value?.id === id) { log.value = data.logs; logError.value = false }
  } catch { logError.value = true; ElMessage.error('无法获取实时日志') }
}
function close() { revision++; selected.value = null; log.value = ''; logError.value = false }
async function refresh() {
  if (fetching.value) return
  fetching.value = true
  try {
    const currentPage = page.value, status = appliedStatus.value
    const data = status ? { items: await readPagedSnapshot(async p => (await builds.tasks(p)).data, 20, () => !disposed && status === appliedStatus.value) } : (await builds.tasks(currentPage)).data
    if (disposed || !data.items || status !== appliedStatus.value || (!status && data.page !== page.value)) return
    if (data.items.some(item => item.status === 'succeeded' && rows.value.some(r => r.id === item.id && active(r)))) emit('registered')
    rows.value = data.items; lastScan = Date.now()
    if (status) page.value = Math.min(page.value, Math.max(1, Math.ceil(filteredRows.value.length / 20)))
    if (selected.value && (active(selected.value) || (selected.value.status === 'failed' && !selected.value.can_retry))) {
      await inspect(selected.value.id)
    }
    failed.value = false
  } catch { failed.value = true }
  finally { fetching.value = false }
}
function applyStatus() { if (fetching.value) return; appliedStatus.value = statusFilter.value; page.value = 1; rows.value = []; refresh() }

async function planned(data) {
  formOpen.value = false
  if (data.result === 'reusable') {
    ElMessage.success('已有相同镜像 #' + data.image_id + (data.is_active ? '，可直接使用' : '，请在镜像列表启用'))
    emit('registered')
    return
  }
  if (data.result === 'building') ElMessage.info('已有相同方案，已打开原任务')
  page.value = 1
  await inspect(data.task.id)
  await refresh()
}
async function decide(action) {
  const task = selected.value
  if (busy.value || !task) return
  busy.value = true
  try {
    if (action === 'retry') await ElMessageBox.confirm('按上次已确认的相同方案重试构建？', '重试构建')
    await builds.decide(task, action)
    ElMessage.success(action === 'reject' ? '已拒绝' : '已加入构建队列')
    if (selected.value?.id === task.id) await inspect(task.id)
    await refresh()
  } catch (e) {
    if (e !== 'cancel' && e !== 'close') ElMessage.error(buildRequestIssue(e).message)
  } finally { busy.value = false }
}
async function load() {
  try { config.value = (await builds.capabilities()).data; configFailed.value = false }
  catch { config.value = null; configFailed.value = true }
  await refresh()
}
function move(step) { page.value += step; if (!appliedStatus.value) refresh() }
onMounted(() => {
  load()
  timer = setInterval(() => {
    if (!busy.value && (!appliedStatus.value || Date.now() - lastScan >= 30000) && (rows.value.some(active) || selected.value || (config.value?.enabled && page.value === 1))) refresh()
  }, 8000)
})
onUnmounted(() => { disposed = true; clearInterval(timer); revision++ })
</script>

<template>
  <section class="table-surface builds">
    <div class="table-heading">
      <div><h2>镜像构建</h2><p>查看表单和 AI 助手提交的构建任务</p></div>
      <div class="page-actions">
        <el-button @click="load">刷新任务</el-button>
        <el-button type="primary" :disabled="!config?.enabled" @click="formOpen = true">构建镜像</el-button>
      </div>
    </div>
    <el-alert v-if="configFailed" type="warning" title="构建服务配置暂不可用，无法提交新构建；历史任务仍可查看" :closable="false" />
    <el-alert v-else-if="config && !config.enabled" type="info" title="管理员尚未启用镜像构建服务" :closable="false" />
    <el-alert v-if="failed" type="warning" title="构建任务加载失败，请刷新重试" :closable="false" />
    <div class="build-filters"><el-select v-model="statusFilter" :disabled="fetching" clearable placeholder="全部任务状态"><el-option v-for="(label, value) in labels" :key="value" :label="label" :value="value" /></el-select><el-button :loading="fetching" @click="applyStatus">筛选全部任务</el-button><span v-if="appliedStatus && !failed && !fetching">已读取全部任务；运行中的任务约每 30 秒检查更新</span></div>
    <el-table v-loading="fetching" :data="visibleRows" :empty-text="failed ? '构建任务暂不可用' : appliedStatus ? '没有符合条件的任务' : '暂无构建任务'">
      <el-table-column prop="id" label="ID" width="70" />
      <el-table-column prop="display_name" label="镜像" min-width="160" />
      <el-table-column prop="base" label="基础镜像" min-width="125" />
      <el-table-column label="来源" width="88"><template #default="{row}">{{ row.source === 'ui' ? '表单' : 'AI 助手' }}</template></el-table-column>
      <el-table-column label="状态" width="105"><template #default="{row}">
        <el-tag :type="row.status === 'succeeded' ? 'success' : active(row) ? 'primary' : ['failed','scan_blocked'].includes(row.status) ? 'danger' : 'info'">{{ labels[row.status] }}</el-tag>
      </template></el-table-column>
      <el-table-column prop="creator" label="创建人" />
      <el-table-column label="创建时间" width="175"><template #default="{row}">{{ date(row.created_at) }}</template></el-table-column>
      <el-table-column label="耗时" width="95"><template #default="{row}">{{ elapsed(row) }}</template></el-table-column>
      <el-table-column fixed="right" label="操作" width="140"><template #default="{row}">
        <div class="table-actions"><el-button link type="primary" @click="inspect(row.id)">详情与日志</el-button></div>
      </template></el-table-column>
    </el-table>
    <div class="table-pagination">
      <el-button :disabled="page === 1 || fetching" @click="move(-1)">上一页</el-button>第 {{ page }} 页
      <el-button :disabled="fetching || (appliedStatus ? page * 20 >= filteredRows.length : rows.length < 20)" @click="move(1)">下一页</el-button>
    </div>
  </section>
  <el-dialog v-model="formOpen" width="min(680px,94vw)" title="构建开发环境镜像" :close-on-click-modal="false" destroy-on-close>
    <ImageBuildForm v-if="config" :capabilities="config" @planned="planned" />
  </el-dialog>
  <el-drawer :model-value="!!selected" size="min(760px,96vw)" title="构建方案与任务详情" @close="close">
    <template v-if="selected">
      <div class="task-summary"><strong>任务 #{{ selected.id }}</strong><span>{{ labels[selected.status] || selected.status || '未知状态' }}</span><small>已尝试 {{ selected.attempt_count ?? '未知' }} 次</small></div>
      <el-alert v-if="selected.error_message" type="error" :title="buildFailureMessage(selected, log)" :closable="false" />
      <el-alert v-if="selected.status === 'awaiting_approval'" type="info" :closable="false"
                :title="(selected.source === 'agent' ? '请在 AI 助手中确认 · ' : '') + '确认截止 ' + date(selected.expires_at)" />
      <ImageBuildPreview v-if="selected.preview" :plan="selected.preview" />
      <el-alert v-else type="warning" title="构建方案暂不可用" :closable="false" />
      <p v-if="selected.image_digest" class="digest">Digest · {{ selected.image_digest }}</p>
      <el-alert v-if="selected.scan_result" :type="selected.scan_result.critical || selected.scan_result.high ? 'warning' : 'success'"
                :title="'严重漏洞 ' + selected.scan_result.critical + ' · 高危漏洞 ' + selected.scan_result.high" :closable="false" />
      <pre v-if="selected.scan_result?.findings?.length">{{ selected.scan_result.findings.join('\n') }}</pre>
      <el-collapse>
        <el-collapse-item title="BuildSpec"><pre>{{ JSON.stringify(selected.build_spec, null, 2) }}</pre></el-collapse-item>
        <el-collapse-item title="依赖锁定及构建参数"><pre>{{ JSON.stringify(selected.resolved_spec, null, 2) }}</pre></el-collapse-item>
        <el-collapse-item title="Dockerfile"><pre>{{ selected.resolved_spec?.dockerfile || '暂无' }}</pre></el-collapse-item>
      </el-collapse>
      <div class="monitor-header">
        <h3>构建日志 · 最近输出</h3>
        <el-button v-if="['building','pushing'].includes(selected.status)" @click="liveLogs">读取实时日志</el-button>
      </div><el-alert v-if="logError" type="warning" title="日志读取失败，请重试" :closable="false" /><pre>{{ log || (logError ? '日志暂不可用' : '暂无日志') }}</pre>
    </template>
    <template #footer>
      <el-button @click="close">关闭</el-button>
      <template v-if="selected?.source === 'ui' && selected.can_manage && selected.status === 'awaiting_approval'">
        <el-button :disabled="busy" @click="decide('reject')">拒绝</el-button>
        <el-button :loading="busy" type="primary" @click="decide('confirm')">确认构建</el-button>
      </template>
      <el-button v-if="selected?.can_manage && selected.can_retry" type="primary" :loading="busy" @click="decide('retry')">重试构建</el-button>
    </template>
  </el-drawer>
</template>

<style scoped>
.builds { margin-top: var(--section-gap); }
.task-summary { display:flex; align-items:center; flex-wrap:wrap; gap:10px; margin-bottom:16px; padding:14px; border:1px solid var(--border); border-radius:10px; background:var(--surface-muted); }
.task-summary span { padding:3px 8px; color:var(--primary); background:var(--primary-soft); border-radius:6px; }
.task-summary small { color:var(--text-secondary); }
.build-filters { display:flex; flex-wrap:wrap; align-items:center; gap:10px; padding:0 var(--panel-padding) var(--panel-gap); }
.build-filters .el-select { width:180px; }
.build-filters span { color:var(--text-secondary); font-size:12px; }
pre { white-space: pre-wrap; overflow-wrap: anywhere; background: var(--surface-muted); padding: 12px; max-height: 45vh; overflow: auto; }
.digest { overflow-wrap: anywhere; }
</style>
