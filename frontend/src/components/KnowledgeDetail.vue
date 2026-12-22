<script setup>
import { computed, onMounted, ref, watch } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { useUserStore } from '../stores/user'
import { safeReport } from '../utils/reportPreview'
import * as api from '../api/knowledge'
import { labels, message, locator, newChunkState } from '../utils/knowledge'
import { formatRunTime } from '../utils/agent-monitoring'

const props = defineProps({ id: Number, job: Object, initialVersion: Number, manage: Boolean })
const emit = defineEmits(['close','track'])
const admin = useUserStore().hasRole('admin')
const report = ref(''), version = ref(null)
async function act(row, action) {
  try {
    await ElMessageBox.confirm(action === 'restore' ? '校验通过后将切换到所选版本，缺失向量会重新生成并可能产生费用。' : '清理历史向量后仍保留原件和统计事实，恢复时可能产生费用。', '确认版本操作')
    const { data } = await api.historyAction(props.id, row.id, action)
    emit('track', { job: data, title: doc.value.title })
  } catch (e) { if (e instanceof Error) ElMessage.error(message(e)) }
}
watch(() => version.value, async id => {
  report.value = ''
  if (!id || doc.value?.source_type !== 'report') return
  try {
    const { data } = await api.preview(props.id, id)
    if (id === version.value) report.value = safeReport(data)
  } catch { ElMessage.warning('暂时无法预览，请下载原件查看') }
}, { flush:'post' })
const doc = ref(null), history = ref([]), parts = ref(newChunkState()), loading = ref(false), loadError = ref(false)
const selected = computed(() => history.value.find(v => v.id === version.value))
const pages = computed(() => Object.values(selected.value?.processing_metadata?.ocr_pages || {}))
let serial = 0
async function refresh() {
  loading.value = true
  try {
    const [info, versions] = await Promise.all([api.detail(props.id), api.versions(props.id)])
    doc.value = info.data
    history.value = versions.data
    loadError.value = false
    version.value ??= props.initialVersion || info.data.current_version_id || versions.data[0]?.id
    await loadChunks()
  } catch (error) { loadError.value = true; ElMessage.error(message(error)) }
  finally { loading.value = false }
}
async function loadChunks() {
  const request = ++serial
  if (!parts.value.open.length || !version.value) return
  try {
    const { data } = await api.chunks(props.id, version.value, parts.value.page)
    if (request === serial) Object.assign(parts.value, data)
  } catch (error) { ElMessage.error(message(error)) }
}
async function download(item) {
  try { await api.download(props.id, item) }
  catch { ElMessage.error('下载失败，请刷新后重试或联系管理员检查原文件') }
}
watch(() => props.job?.status, refresh)
watch(version, () => { parts.value = newChunkState(); serial++ })
onMounted(refresh)
</script>

<template>
  <el-drawer :model-value="true" size="min(96vw, 790px)" title="文档详情" @closed="emit('close')">
    <el-skeleton v-if="loading && !doc" :rows="6" animated />
    <el-alert v-if="loadError" :title="doc ? '详情刷新失败，当前显示上次获取的数据' : '文档详情加载失败'" type="error" :closable="false"><el-button text @click="refresh">重试</el-button></el-alert>
    <template v-if="doc">
      <div class="document-summary"><div><span class="summary-label">文档</span><h2>{{ doc.title }}</h2><p>{{ doc.description || '暂无说明' }}</p></div><div class="summary-meta"><span>当前生效版本 <b>{{ doc.current_version ? 'V' + doc.current_version : '暂无' }}</b></span><span>文档分块 <b>{{ doc.chunk_count ?? '暂无' }}</b></span></div></div>
      <el-alert v-if="doc.job?.error_message" type="warning" :closable="false" :title="doc.job.error_message" />
      <h3>版本记录</h3>
      <el-table :data="history" max-height="300">
        <el-table-column label="版本" width="75"><template #default="{ row }">V{{ row.version_number }}</template></el-table-column>
        <el-table-column label="文件名" prop="original_filename" min-width="140" show-overflow-tooltip />
        <el-table-column label="状态" width="110"><template #default="{ row }">{{ labels[row.status] }}</template></el-table-column>
        <el-table-column label="分块" prop="chunk_count" width="75" />
        <el-table-column label="操作" min-width="220">
          <template #default="{ row }">
            <div class="table-actions">
            <el-button link type="primary" @click="version = row.id">{{ version === row.id ? '已选中' : '选择' }}</el-button>
            <el-button link type="primary" @click="download(row)">下载原件</el-button>
            <template v-if="manage && row.status === 'superseded' && doc.status !== 'processing'">
              <el-button v-if="admin || doc.source_type === 'upload'" link type="primary" @click="act(row,'restore')">回滚</el-button>
              <el-button v-if="admin" link type="danger" @click="act(row,'prune')">清理索引</el-button>
            </template>
            </div>
          </template>
        </el-table-column>
      </el-table>
      <template v-if="selected">
        <h3>V{{ selected.version_number }} · {{ selected.original_filename }}</h3>
        <p>{{ selected.file_size == null ? '文件大小未知' : (selected.file_size / 1024).toFixed(1) + ' KiB' }} · {{ formatRunTime(selected.created_at) }}</p>
        <template v-if="doc.source_type === 'report'">
          <p>{{ doc.period_start }} 至 {{ doc.period_end }}（不含） · 覆盖 {{ selected.quality?.covered }}/{{ selected.quality?.days }} 天</p>
          <el-alert v-if="selected.generation_reason" type="warning" :title="selected.generation_reason" :closable="false"/>
          <article class="preview" v-html="report"></article>
        </template>
        <el-alert v-if="selected.error_message" type="error" :closable="false" :title="selected.error_message" />
        <details v-if="pages.length"><summary>图片文字识别 · {{ pages.length }} 页</summary>
          <p v-for="p in pages" :key="p.page">第 {{ p.page }} 页 · {{ labels[p.status] }} {{ p.error_message }}</p>
        </details>
        <el-collapse v-model="parts.open" @change="loadChunks">
          <el-collapse-item name="chunks" :title="'查看文档分块（' + selected.chunk_count + '）'">
            <el-empty v-if="!parts.items.length" description="暂无分块" />
            <article v-for="item in parts.items" :key="item.chunk_uid">
              <strong>#{{ item.chunk_index + 1 }} · {{ locator(item.source_locator) }} · {{ item.token_count }} Token</strong>
              <p>解析 {{ labels[item.parse_status] }} · 向量生成 {{ labels[item.embedding_status] }} · 入库 {{ labels[item.index_status] }}</p>
              <el-alert v-if="item.error_message" type="error" :title="item.error_message" :closable="false" />
              <pre>{{ item.content }}</pre>
            </article>
            <el-pagination v-model:current-page="parts.page" layout="prev, pager, next" :page-size="5" :total="parts.total" @current-change="loadChunks" />
          </el-collapse-item>
        </el-collapse>
      </template>
    </template>
  </el-drawer>
</template>
<style scoped>
.preview { overflow:auto }
.document-summary { padding:18px; border:1px solid var(--border); border-radius:10px; background:var(--surface-muted); }
.document-summary h2 { margin:6px 0; }
.document-summary p { margin:6px 0 0; }
.summary-label { color:var(--primary); font-size:12px; font-weight:600; }
.summary-meta { display:flex; flex-wrap:wrap; gap:10px 24px; margin-top:16px; color:var(--text-secondary); font-size:12px; }
.summary-meta b { color:var(--text-primary); }
.preview :deep(td),.preview :deep(th) { padding:7px; border:1px solid var(--el-border-color) }
h2,h3,article { overflow-wrap:anywhere }
h3 { margin:24px 0 12px }
p { color:var(--text-secondary); line-height:1.6 }
details { margin:12px 0 }
article { background:var(--el-fill-color-lighter); padding:16px; margin:0 0 14px; border-radius:10px }
pre { white-space:pre-wrap; font:inherit; margin:0 }
</style>
