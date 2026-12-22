<script setup>
import { ref, onMounted, onUnmounted } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { reportTasks, changeReport, schedule } from '../api/knowledge'
import { isPending, labels, message, reportView, types } from '../utils/knowledge'
import KnowledgeDetail from './KnowledgeDetail.vue'
import KnowledgeSnapshot from './KnowledgeSnapshot.vue'

const emit = defineEmits(['close'])
const rows = ref([]), total = ref(0), page = ref(1), busy = ref(false), error = ref(''), loading = ref(false)
const kind = ref('snapshot'), start = ref('')
const report = ref(null), snapshotId = ref(null)
let timer, controller, closed = false
async function refresh() {
  if (closed) return
  clearTimeout(timer)
  controller?.abort()
  const current = controller = new AbortController()
  loading.value = true
  try {
    const { data } = await reportTasks(page.value, current.signal)
    if (current.signal.aborted) return
    rows.value = data.items
    total.value = data.total
    error.value = ''
    if (rows.value.some(isPending)) timer = setTimeout(refresh, 2500)
  } catch (e) {
    if (current.signal.aborted) return
    error.value = message(e)
    if (!e.response || e.response.status >= 500) timer = setTimeout(refresh, 8000)
  } finally { if (!current.signal.aborted) loading.value = false }
}
async function submit(row, action) {
  if (busy.value) return
  busy.value = true
  try {
    if (action === 'regenerate') await ElMessageBox.confirm('将重新计算本期统计，生成新版本并重新入库，可能产生模型费用。', '重新生成报告')
    if (!row) {
      const { data } = await schedule({ kind: kind.value, start: start.value })
      ElMessage.success('新增 ' + data.created + ' 个任务，跳过 ' + data.skipped + ' 位无活动用户')
      page.value = 1
    } else await changeReport(row, action)
    await refresh()
  } catch (e) { if (e instanceof Error) ElMessage.error(message(e)) }
  finally { busy.value = false }
}
onMounted(refresh)
onUnmounted(() => { closed = true; clearTimeout(timer); controller?.abort() })
</script>
<template>
  <el-drawer :model-value="true" title="报告任务" size="min(96vw, 1000px)" @closed="emit('close')">
    <div class="schedule-panel"><strong>创建报告任务</strong><p>选择已结束的统计周期。周报从周一开始，同时为平台和符合条件的用户创建任务；月报从每月第一天开始。</p>
    <div class="controls">
      <el-select v-model="kind" style="width:150px">
        <el-option value="snapshot" label="日快照" /><el-option value="platform_weekly_report" label="平台与用户周报"/><el-option value="platform_monthly_report" label="平台月报"/>
      </el-select>
      <el-date-picker v-model="start" value-format="YYYY-MM-DD" placeholder="统计开始日期" />
      <el-button type="primary" :disabled="!start" :loading="busy" @click="submit()">创建任务</el-button>
      <el-button @click="refresh">刷新</el-button>
    </div></div>
    <div class="list-heading"><strong>任务列表</strong><span>查看生成、入库和失败状态</span></div>
    <el-alert v-if="error" type="error" :title="rows.length ? error + '，显示上次获取的记录' : error" :closable="false"/>
    <el-table v-loading="loading" :data="rows" :empty-text="error ? '任务列表暂不可用' : '暂无报告任务'">
      <el-table-column label="类型 / 范围" min-width="160"><template #default="{ row }">{{ row.report_type === 'snapshot' ? '每日快照' : types[row.report_type] || row.report_type || '未知类型' }} · {{ row.scope_id ? '用户 '+row.scope_id : '平台' }}</template></el-table-column>
      <el-table-column label="周期（不含结束日）" min-width="210"><template #default="{ row }">{{ row.period_start }} 至 {{ row.period_end }}</template></el-table-column>
      <el-table-column label="生成 / 入库状态" min-width="180"><template #default="{ row }">
        {{ labels[row.status] }} {{ row.analysis_status === 'degraded' ? '· 仅统计' : '' }}
        <div v-if="row.ingestion_job_id">入库任务 #{{ row.ingestion_job_id }}</div>
        <div v-if="row.error_message" class="error">{{ labels[row.error_code] }} {{ row.error_message }}</div>
      </template></el-table-column>
      <el-table-column label="操作" min-width="185"><template #default="{ row }">
        <el-button v-if="reportView(row) === 'snapshot'" link type="primary" @click="snapshotId = row.id">查看快照</el-button>
        <el-button v-if="reportView(row) === 'report'" link type="primary" @click="report = row">查看报告</el-button>
        <el-button v-if="row.status === 'failed'" :disabled="busy" link type="primary" @click="submit(row,'retry')">重试</el-button>
        <el-button v-if="row.status === 'succeeded' && row.report_type !== 'snapshot'" :disabled="busy" link type="primary" @click="submit(row,'regenerate')">重新生成</el-button>
      </template></el-table-column>
    </el-table>
    <el-pagination v-model:current-page="page" :total="total" :page-size="10" layout="prev,pager,next" @current-change="refresh" />
  </el-drawer>
  <KnowledgeDetail v-if="report" append-to-body :id="report.document_id" :initial-version="report.version_id" @close="report = null" />
  <KnowledgeSnapshot v-if="snapshotId" :id="snapshotId" @close="snapshotId = null" />
</template>
<style scoped>
.controls { display:flex; flex-wrap:wrap; gap:12px; margin:18px 0 }
.schedule-panel { padding:16px; border:1px solid var(--border); border-radius:10px; background:var(--surface-muted); }
.schedule-panel p { color:var(--text-secondary); font-size:12px; line-height:1.7; }
.schedule-panel .controls { margin-bottom:0; }
.list-heading { display:flex; justify-content:space-between; gap:10px; flex-wrap:wrap; margin:24px 0 12px; }
.list-heading span { color:var(--text-secondary); font-size:12px; }
.error { color:var(--el-color-danger) }
.el-pagination { margin-top:16px }
</style>
