<script setup>
import { onMounted, onUnmounted, ref } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import * as builds from '../../api/imageBuilds'
import { buildFailureMessage, buildRequestIssue } from '../../utils/imageBuilds'
import ImageBuildPreview from './ImageBuildPreview.vue'
import ImageBuildForm from './ImageBuildForm.vue'

const emit = defineEmits(['registered'])
const config = ref(null), rows = ref([]), page = ref(1), failed = ref(false)
const formOpen = ref(false), selected = ref(null), log = ref(''), busy = ref(false)
const labels = { awaiting_approval: '待确认', queued: '排队中', building: '构建中', pushing: '推送中',
  scanning: '安全扫描', succeeded: '已登记', failed: '失败', cancelled: '已取消', rejected: '已拒绝', scan_blocked: '扫描阻断' }
const active = task => ['awaiting_approval','queued','building','pushing','scanning'].includes(task.status)
const asDate = s => new Date(s.endsWith('Z') ? s : s + 'Z')
const date = s => s ? asDate(s).toLocaleString('zh-CN', { hour12: false }) : '—'
const elapsed = task => !task.started_at ? '—' : Math.max(0, Math.round(((task.finished_at ? asDate(task.finished_at) : Date.now()) - asDate(task.started_at)) / 1000)) + ' 秒'
let timer, revision = 0, fetching = false

async function inspect(id) {
  const ticket = ++revision
  try {
    const [detail, output] = await Promise.all([builds.detail(id), builds.logs(id)])
    if (ticket !== revision) return
    selected.value = detail.data
    log.value = output.data.logs
  } catch { if (ticket === revision) ElMessage.error('无法加载构建详情') }
}
async function liveLogs() {
  const id = selected.value.id
  try {
    const { data } = await builds.logs(id, true)
    if (selected.value?.id === id) log.value = data.logs
  } catch { ElMessage.error('无法获取实时日志') }
}
function close() { revision++; selected.value = null; log.value = '' }
async function refresh() {
  if (fetching) return
  fetching = true
  try {
    const { data } = await builds.tasks(page.value)
    if (data.page !== page.value) return
    if (data.items.some(item => item.status === 'succeeded' && rows.value.some(r => r.id === item.id && active(r)))) emit('registered')
    rows.value = data.items
    if (selected.value && (active(selected.value) || (selected.value.status === 'failed' && !selected.value.can_retry))) {
      await inspect(selected.value.id)
    }
    failed.value = false
  } catch { failed.value = true }
  finally { fetching = false }
}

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
  try { config.value = (await builds.capabilities()).data } catch { failed.value = true; return }
  await refresh()
}
function move(step) { page.value += step; refresh() }
onMounted(() => {
  load()
  timer = setInterval(() => {
    if (!busy.value && (rows.value.some(active) || selected.value || (config.value?.enabled && page.value === 1))) refresh()
  }, 8000)
})
onUnmounted(() => { clearInterval(timer); revision++ })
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
    <el-alert v-if="failed" type="warning" title="构建服务暂不可用，请刷新重试" :closable="false" />
    <el-alert v-else-if="config && !config.enabled" type="info" title="管理员尚未启用镜像构建服务" :closable="false" />
    <el-table :data="rows" empty-text="暂无构建任务">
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
      <el-table-column fixed="right" label="操作" width="116"><template #default="{row}">
        <el-button link type="primary" @click="inspect(row.id)">详情与日志</el-button>
      </template></el-table-column>
    </el-table>
    <div class="table-pagination">
      <el-button :disabled="page === 1" @click="move(-1)">上一页</el-button>第 {{ page }} 页
      <el-button :disabled="rows.length < 20" @click="move(1)">下一页</el-button>
    </div>
  </section>
  <el-dialog v-model="formOpen" width="min(680px,94vw)" title="构建开发环境镜像" :close-on-click-modal="false" destroy-on-close>
    <ImageBuildForm v-if="config" :capabilities="config" @planned="planned" />
  </el-dialog>
  <el-drawer :model-value="!!selected" size="min(760px,96vw)" title="构建方案与任务详情" @close="close">
    <template v-if="selected">
      <p>#{{ selected.id }} · {{ labels[selected.status] }} · 已尝试 {{ selected.attempt_count }} 次</p>
      <el-alert v-if="selected.error_message" type="error" :title="buildFailureMessage(selected, log)" :closable="false" />
      <el-alert v-if="selected.status === 'awaiting_approval'" type="info" :closable="false"
                :title="(selected.source === 'agent' ? '请在 AI 助手中确认 · ' : '') + '确认截止 ' + date(selected.expires_at)" />
      <ImageBuildPreview :plan="selected.preview" />
      <p v-if="selected.image_digest" class="digest">Digest · {{ selected.image_digest }}</p>
      <el-alert v-if="selected.scan_result" :type="selected.scan_result.critical || selected.scan_result.high ? 'warning' : 'success'"
                :title="'严重漏洞 ' + selected.scan_result.critical + ' · 高危漏洞 ' + selected.scan_result.high" :closable="false" />
      <pre v-if="selected.scan_result?.findings.length">{{ selected.scan_result.findings.join('\n') }}</pre>
      <el-collapse>
        <el-collapse-item title="BuildSpec"><pre>{{ JSON.stringify(selected.build_spec, null, 2) }}</pre></el-collapse-item>
        <el-collapse-item title="依赖锁定及构建参数"><pre>{{ JSON.stringify(selected.resolved_spec, null, 2) }}</pre></el-collapse-item>
        <el-collapse-item title="Dockerfile"><pre>{{ selected.resolved_spec.dockerfile }}</pre></el-collapse-item>
      </el-collapse>
      <div class="monitor-header">
        <h3>构建日志 · 最近输出</h3>
        <el-button v-if="['building','pushing'].includes(selected.status)" @click="liveLogs">读取实时日志</el-button>
      </div><pre>{{ log || '暂无日志' }}</pre>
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
pre { white-space: pre-wrap; overflow-wrap: anywhere; background: var(--surface-muted); padding: 12px; max-height: 45vh; overflow: auto; }
.digest { overflow-wrap: anywhere; }
</style>
