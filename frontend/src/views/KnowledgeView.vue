<script setup>
import { computed, onMounted, onUnmounted, reactive, ref } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { useUserStore } from '../stores/user'
import * as api from '../api/knowledge'
import { labels, types, message, isPending, progressText, creatorName } from '../utils/knowledge'
import KnowledgeDetail from '../components/KnowledgeDetail.vue'
import KnowledgeSearch from '../components/KnowledgeSearch.vue'
import KnowledgeReportTasks from '../components/KnowledgeReportTasks.vue'
const reports = ref(false), dates = ref([])
const searching = ref(false)

const admin = useUserStore().hasRole('admin')
const rows = ref([]), stats = ref({}), page = ref(1), loading = ref(false)
const loadFailed = ref(false), loaded = ref(false)
const filters = reactive({ creator: '', visibility_scope: '', source_type: '', document_type: '' })
const hasFilters = computed(() => Object.values(filters).some(Boolean) || Boolean(dates.value?.length))
function resetFilters() { Object.assign(filters, { creator: '', visibility_scope: '', source_type: '', document_type: '' }); dates.value = []; load(true) }
const cards = { total: '文档总数', active: '已入库', processing: '处理中', failed: '处理失败' }
const selected = ref(null), target = ref(null), dialog = ref(false), busy = ref(false)
const fields = reactive({ title: '', description: '', document_type: 'technical_document' })
const file = ref(null), percent = ref(0), task = ref(null), taskTitle = ref('')
let timer, disposed = false, request = 0, polling = false

async function load(first = false) {
  if (first) page.value = 1
  const id = ++request
  loading.value = true
  try {
    const { data } = await api.documents({ ...filters, page: page.value, period_start: dates.value?.[0], period_end: dates.value?.[1] })
    if (id !== request || disposed) return
    if (!data.items.length && page.value > 1) { page.value--; return load() }
    rows.value = data.items
    stats.value = data.stats
    loaded.value = true
    loadFailed.value = false
    schedule()
  } catch (error) { if (id === request && !disposed) { loadFailed.value = true; ElMessage.error(message(error)) } }
  finally { if (id === request) loading.value = false }
}
function schedule() {
  clearTimeout(timer)
  if (!disposed && !polling && (isPending(task.value) || rows.value.some(row => isPending(row.job)))) {
    timer = setTimeout(poll, 1800)
  }
}
async function poll() {
  polling = true
  try {
    const tasks = [task.value, ...rows.value.map(row => row.job)].filter(isPending)
    const ids = [...new Set(tasks.map(t => t.id))]
    let refresh = false
    await Promise.all(ids.map(async id => {
      const { data } = await api.job(id)
      if (disposed) return
      if (task.value?.id === id) task.value = data
      const row = rows.value.find(r => r.job?.id === id)
      if (row) row.job = data
      if (!isPending(data)) refresh = true
    }))
    if (refresh && !disposed) await load()
  } catch (error) {
    if (error.response?.status === 404) {
      task.value = null
      await load()
    } else if (!disposed) {
      ElMessage.warning('暂时无法获取进度，稍后自动恢复')
      timer = setTimeout(poll, 6000)
      return
    }
  } finally { polling = false }
  schedule()
}
function open(row = null) {
  target.value = row
  fields.title = fields.description = ''
  fields.document_type = 'technical_document'
  file.value = null
  percent.value = 0
  dialog.value = true
}
async function submit() {
  if (!file.value || busy.value) return
  busy.value = true
  try {
    const { data } = await api.upload(target.value?.id, file.value, fields, n => { percent.value = n })
    task.value = data
    taskTitle.value = target.value?.title || fields.title || file.value.name
    dialog.value = false
    schedule()
    await load(true)
  } catch (error) { ElMessage.error(message(error)) }
  finally { busy.value = false }
}
async function retry(job, title) {
  try {
    task.value = (await api.retry(job.id)).data
    taskTitle.value = title
    schedule()
    await load()
  } catch (error) { ElMessage.error(message(error)) }
}
function track({ job, title }) {
  task.value = job
  taskTitle.value = title
  selected.value = null
  schedule()
  load()
}
async function remove(row) {
  try {
    await ElMessageBox.confirm('将删除《' + row.title + '》的所有版本、原文件和向量。确认继续？', '删除文档', { type: 'warning' })
    task.value = (await api.remove(row.id)).data
    taskTitle.value = row.title
    await load()
  } catch (error) { if (error instanceof Error) ElMessage.error(message(error)) }
}
onMounted(() => load())
onUnmounted(() => { disposed = true; clearTimeout(timer) })
</script>

<template>
  <main>
    <div class="page-heading">
      <div><h1>知识库</h1><p>{{ admin ? '管理平台和用户文档，上传的文档归平台所有。' : '管理个人文档，查看入库进度和历史版本。' }}</p></div>
      <div class="page-actions">
        <el-button :loading="loading" @click="load()">刷新</el-button>
        <el-button @click="searching = true">知识检索</el-button>
        <el-button v-if="admin" @click="reports = true">报告任务</el-button>
        <el-button type="primary" @click="open()">＋ 上传文档</el-button>
      </div>
    </div>
    <el-alert v-if="loadFailed" class="notice" type="error" :closable="false"
              :title="loaded ? '文档列表刷新失败，当前显示上次获取的数据。' : '文档列表暂不可用，请刷新重试。'">
      <el-button text @click="load()">重试</el-button>
    </el-alert>
    <div class="knowledge-overview"><div><h2>文档概览</h2><p>上传后，文档需要完成后台处理才能用于检索。</p></div><el-button text type="primary" @click="searching = true">检索知识库 →</el-button></div>
    <div class="cards">
      <section v-for="(label, key) in cards" :key="key" class="table-surface">
        {{ label }}<strong>{{ stats[key] ?? '—' }}</strong>
      </section>
    </div>
    <section v-if="task" class="table-surface task">
      <div class="line">
        <strong>{{ taskTitle }} · {{ task.job_type === 'delete' ? '删除文档' : '文档入库' }}</strong>
        <el-button v-if="!isPending(task)" link @click="task = null">关闭</el-button>
      </div>
      <el-progress :percentage="task.progress_percent" :status="task.status === 'failed' ? 'exception' : task.status === 'succeeded' ? 'success' : undefined" />
      <span>{{ progressText(task) }}</span>
      <el-button v-if="task.status === 'failed'" link type="primary" @click="retry(task, taskTitle)">重新处理</el-button>
      <div v-if="task.job_type === 'ingest'" class="steps">
        <span v-for="key in ['validating','parsing','ocr','cleaning','chunking','embedding','indexing','verifying']" :key="key" :class="task.steps[key]">
          {{ labels[key] }} · {{ labels[task.steps[key]] }}
        </span>
      </div>
    </section>
    <section class="table-surface">
      <div class="table-heading"><div><h2>文档列表</h2><p>上传完成后仍需等待解析、索引和校验完成</p></div><span>{{ stats.total == null ? '数量暂不可用' : `共 ${stats.total} 份` }}</span></div>
      <div class="filter-heading"><strong>筛选文档</strong><el-button v-if="hasFilters" text @click="resetFilters">重置条件</el-button></div>
      <div class="filters" aria-label="文档筛选条件">
        <el-input v-if="admin" v-model.trim="filters.creator" clearable placeholder="创建人完整用户名" @clear="load(true)" @keyup.enter="load(true)" />
        <el-select v-if="admin" v-model="filters.visibility_scope" clearable placeholder="全部范围">
          <el-option label="平台" value="platform" /><el-option label="用户" value="user" />
        </el-select>
        <el-select v-model="filters.source_type" clearable placeholder="全部来源">
          <el-option label="上传" value="upload" /><el-option label="报告" value="report" />
        </el-select>
        <el-select v-model="filters.document_type" clearable placeholder="全部类型">
          <el-option v-for="(label, value) in types" :key="value" :value="value" :label="label" />
        </el-select>
        <el-date-picker v-model="dates" type="daterange" value-format="YYYY-MM-DD" start-placeholder="统计起日" end-placeholder="结束日（不含）" />
        <el-button @click="load(true)">筛选</el-button>
      </div>
      <el-table v-loading="loading" :data="rows" :empty-text="loadFailed ? '数据加载失败，请重试' : hasFilters ? '没有符合筛选条件的文档' : '暂无文档'" row-key="id">
        <el-table-column label="名称" min-width="175" show-overflow-tooltip>
          <template #default="{ row }"><el-button link type="primary" @click="selected = row">{{ row.title }}</el-button></template>
        </el-table-column>
        <el-table-column label="类型" width="106"><template #default="{ row }">{{ types[row.document_type] || row.document_type }}</template></el-table-column>
        <el-table-column label="来源" width="76"><template #default="{ row }">{{ row.source_type === 'upload' ? '上传' : '报告' }}</template></el-table-column>
        <el-table-column label="范围" width="76"><template #default="{ row }">{{ row.visibility_scope === 'platform' ? '平台' : '用户' }}</template></el-table-column>
        <el-table-column label="创建人" min-width="102" show-overflow-tooltip><template #default="{ row }">{{ creatorName(row) }}</template></el-table-column>
        <el-table-column label="生效版本" width="110"><template #default="{ row }">{{ row.current_version ? 'V' + row.current_version + ' 已生效' : '—' }}</template></el-table-column>
        <el-table-column label="统计周期与生成时间" width="245">
          <template #default="{ row }"><template v-if="row.period_start">
            {{ row.period_start }} 至 {{ row.period_end }}（不含）<br/>
            {{ labels[row.quality?.status] }} · {{ row.generated_at && new Date(row.generated_at).toLocaleString('zh-CN') }}
          </template><span v-else>—</span></template>
        </el-table-column>
        <el-table-column label="分块数" prop="chunk_count" width="84" />
        <el-table-column label="最近处理状态" min-width="172">
          <template #default="{ row }">
            <el-button v-if="isPending(row.job)" link type="primary" @click="task = row.job; taskTitle = row.title">{{ labels[row.job.status] }} {{ row.job.progress_percent }}%</el-button>
            <div v-else-if="row.job?.status === 'failed'" class="failed">{{ progressText(row.job) }}
              <el-button v-if="row.source_type !== 'report' && (admin || row.job.job_type !== 'prune')" link type="primary" @click="retry(row.job, row.title)">重试</el-button>
              <el-button v-else-if="admin && row.job.job_type === 'ingest'" link type="primary" @click="reports = true">报告任务</el-button>
            </div>
            <el-tag v-else :type="row.status === 'active' ? 'success' : row.status === 'failed' ? 'danger' : row.status === 'processing' ? 'warning' : 'info'">{{ labels[row.status] || row.status || '未知' }}</el-tag>
          </template>
        </el-table-column>
        <el-table-column label="创建时间" width="175"><template #default="{ row }">{{ new Date(row.created_at + 'Z').toLocaleString('zh-CN') }}</template></el-table-column>
        <el-table-column label="操作" width="200" fixed="right">
          <template #default="{ row }">
            <div class="table-actions">
              <el-button link type="primary" @click="selected = row">详情</el-button>
              <el-button v-if="row.source_type === 'upload'" link type="primary" :disabled="row.status === 'processing'" @click="open(row)">上传新版</el-button>
              <el-button v-if="admin || row.source_type === 'upload'" link type="danger" :disabled="row.status === 'processing'" @click="remove(row)">删除</el-button>
            </div>
          </template>
        </el-table-column>
      </el-table>
      <el-pagination v-model:current-page="page" layout="prev, pager, next" :page-size="10" :total="stats.total || 0" @current-change="load()" />
    </section>
    <el-dialog v-model="dialog" :title="target ? '上传新版 · ' + target.title : '上传文档'" width="min(92vw, 540px)" destroy-on-close
               :show-close="!busy" :close-on-click-modal="false" :close-on-press-escape="!busy">
      <el-form label-position="top">
        <template v-if="!target">
          <el-form-item label="文档名称"><el-input v-model="fields.title" maxlength="255" placeholder="留空使用文件名" /></el-form-item>
          <el-form-item label="文档类型"><el-select v-model="fields.document_type">
            <el-option value="technical_document" label="技术文档" /><el-option value="manual" label="使用手册" />
          </el-select></el-form-item>
          <el-form-item label="说明"><el-input v-model="fields.description" maxlength="1000" type="textarea" /></el-form-item>
        </template>
        <p v-else>新版本校验通过后自动生效，处理期间仍可使用当前版本。</p>
        <el-upload action="#" drag :auto-upload="false" :limit="1" :disabled="busy"
                   accept=".md,.txt,.pdf,.docx,.xlsx,.pptx,.png,.jpg,.jpeg" :on-change="item => file = item.raw"
                   :on-remove="() => file = null" :on-exceed="() => ElMessage.info('请先移除已选文件')">
          <strong>将文件拖到这里，或点击选择</strong>
          <p>PDF、Word、Excel、PPT、MD、TXT、PNG、JPG</p>
        </el-upload>
        <p>文档和问题中的必要文字会发送给向量、重排和大模型服务，请确认内容允许外发。</p>
        <template v-if="busy">正在上传文件<el-progress :percentage="percent" /></template>
      </el-form>
      <template #footer><el-button :disabled="busy" @click="dialog = false">取消</el-button>
        <el-button type="primary" :loading="busy" :disabled="!file" @click="submit">上传并入库</el-button></template>
    </el-dialog>
    <KnowledgeDetail v-if="selected" :id="selected.id" :job="rows.find(r => r.id === selected.id)?.job" manage @track="track" @close="selected = null" />
    <KnowledgeReportTasks v-if="admin && reports" @close="reports = false; load()" />
    <KnowledgeSearch v-if="searching" :admin="admin" @close="searching = false" />
  </main>
</template>

<style scoped>
.knowledge-overview { display:flex; align-items:center; justify-content:space-between; gap:12px; margin:4px 0 14px; }
.knowledge-overview h2 { margin:0; font-size:16px; }
.knowledge-overview p { margin:6px 0 0; font-size:12px; color:var(--text-secondary); }
.filter-heading { display:flex; justify-content:space-between; align-items:center; margin:0 20px 10px; color:var(--text-secondary); font-size:12px; }
.cards { display:grid; grid-template-columns:repeat(4,1fr); gap:16px; margin-bottom:18px }
.cards section,.task { padding:20px; color:var(--text-secondary); font-size:13px }
.cards strong { display:block; font-size:26px; margin-top:12px; color:var(--text-primary) }
.task { margin-bottom:18px; overflow-wrap:anywhere }
.task .el-progress { margin:14px 0 }
.line,.filters,.steps { display:flex; gap:12px; align-items:center; flex-wrap:wrap }
.line { justify-content:space-between; color:var(--text-primary) }
.steps { margin-top:14px; font-size:12px }
.filters { padding:0 20px 16px }
.filters > :is(.el-input,.el-select) { width:155px }
.el-pagination { justify-content:flex-end; padding:16px }
.failed { color:var(--el-color-danger) }
.running { color:var(--primary) }
.succeeded { color:var(--el-color-success) }
@media(max-width:767px) { .cards { grid-template-columns:repeat(2,1fr); gap:10px } .filters > :is(.el-input,.el-select) { width:100% } }
</style>
