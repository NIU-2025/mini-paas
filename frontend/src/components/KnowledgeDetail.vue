<script setup>
import { computed, onMounted, ref, watch } from 'vue'
import { ElMessage } from 'element-plus'
import * as api from '../api/knowledge'
import { labels, message, locator, newChunkState } from '../utils/knowledge'

const props = defineProps({ id: Number, job: Object })
const emit = defineEmits(['close'])
const doc = ref(null), history = ref([]), version = ref(null), parts = ref(newChunkState())
const selected = computed(() => history.value.find(v => v.id === version.value))
const pages = computed(() => Object.values(selected.value?.processing_metadata?.ocr_pages || {}))
let serial = 0
async function refresh() {
  try {
    const [info, versions] = await Promise.all([api.detail(props.id), api.versions(props.id)])
    doc.value = info.data
    history.value = versions.data
    version.value ??= info.data.current_version_id || versions.data[0]?.id
    await loadChunks()
  } catch (error) { ElMessage.error(message(error)) }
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
    <template v-if="doc">
      <h2>{{ doc.title }}</h2>
      <p>{{ doc.description || '暂无说明' }}</p>
      <p>当前生效版本 {{ doc.current_version ? 'V' + doc.current_version : '暂无' }} · {{ doc.chunk_count }} 个分块</p>
      <el-alert v-if="doc.job?.error_message" type="warning" :closable="false" :title="doc.job.error_message" />
      <h3>版本记录</h3>
      <el-table :data="history" max-height="300">
        <el-table-column label="版本" width="75"><template #default="{ row }">V{{ row.version_number }}</template></el-table-column>
        <el-table-column label="文件名" prop="original_filename" min-width="140" show-overflow-tooltip />
        <el-table-column label="状态" width="110"><template #default="{ row }">{{ labels[row.status] }}</template></el-table-column>
        <el-table-column label="分块" prop="chunk_count" width="75" />
        <el-table-column label="操作" width="156">
          <template #default="{ row }">
            <el-button link type="primary" @click="version = row.id">{{ version === row.id ? '已选中' : '选择' }}</el-button>
            <el-button link type="primary" @click="download(row)">下载原件</el-button>
          </template>
        </el-table-column>
      </el-table>
      <template v-if="selected">
        <h3>V{{ selected.version_number }} · {{ selected.original_filename }}</h3>
        <p>{{ (selected.file_size / 1024).toFixed(1) }} KiB · {{ new Date(selected.created_at + 'Z').toLocaleString('zh-CN') }}</p>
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
h2,h3,article { overflow-wrap:anywhere }
h3 { margin:24px 0 12px }
p { color:var(--text-secondary); line-height:1.6 }
details { margin:12px 0 }
article { background:var(--el-fill-color-lighter); padding:16px; margin:0 0 14px; border-radius:10px }
pre { white-space:pre-wrap; font:inherit; margin:0 }
</style>
