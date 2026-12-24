<script setup>
import { onMounted, onUnmounted, reactive, ref } from 'vue'
import api from '../api/client'
import { search } from '../api/knowledge'
import { locator, message, types } from '../utils/knowledge'
import KnowledgeDetail from './KnowledgeDetail.vue'
const props = defineProps({ admin: Boolean })
const emit = defineEmits(['close'])
const form = reactive({ query: '', document_type: '', scope: 'all', target_user_id: '', period: '' })
const result = ref(null), selected = ref(null), loading = ref(false), error = ref('')
const states = { no_match: '暂无匹配内容', no_data: '当前范围暂无可检索文档', unavailable: '检索服务不可用', forbidden: '没有权限访问此范围', degraded: '部分服务不可用', available: '检索完成' }
let controller
const gate = ref('正在检查个人配置…')
onMounted(async () => {
  try {
    const { data } = await api.get('/model-services/personal')
    const missing = [!data.llm.configured && '大语言模型', !data.reranker.configured && '重排序模型'].filter(Boolean)
    gate.value = missing.length ? '请先配置并启用个人' + missing.join('和') : ''
  } catch { gate.value = '个人配置读取失败，请重新打开检索。' }
})
async function run() {
  if (gate.value || !form.query.trim() || loading.value) return
  if (props.admin && form.scope !== 'platform' && form.target_user_id && (!/^[1-9]\d*$/.test(form.target_user_id.trim()) || !Number.isSafeInteger(Number(form.target_user_id)))) { error.value = '用户 ID 必须为有效正整数'; return }
  const args = { query: form.query.trim() }
  if (form.document_type) args.document_type = form.document_type
  if (form.period) args.period = form.period
  if (props.admin) {
    args.scope = form.scope
    if (form.target_user_id && form.scope !== 'platform') args.target_user_id = Number(form.target_user_id)
  }
  controller = new AbortController()
  error.value = ''
  loading.value = true
  result.value = null
  try { result.value = (await search(args, controller.signal)).data }
  catch (e) { if (!controller.signal.aborted) error.value = e.response?.status === 409 ? e.response.data?.detail : message(e) }
  finally { loading.value = false }
}
onUnmounted(() => controller?.abort())
</script>
<template>
  <el-drawer :model-value="true" title="知识检索" size="min(96vw, 720px)" @closed="emit('close')">
    <div class="search-intro"><strong>从已入库文档查找依据</strong><p>按问题、命令或错误码检索；结果只包含当前账号有权访问的内容。</p></div>
    <p v-if="gate">{{ gate }} <router-link to="/model-services">前往模型服务</router-link></p>
    <el-input v-model="form.query" aria-label="检索问题" type="textarea" :rows="3" maxlength="1000" placeholder="输入问题、命令或错误码" />
    <section>
      <el-select v-model="form.document_type" clearable placeholder="全部类型">
        <el-option v-for="(label, key) in types" :key="key" :label="label" :value="key" />
      </el-select>
      <el-select v-model="form.period" clearable placeholder="报告周期">
        <el-option label="上周" value="last_week" /><el-option label="上个月" value="last_month" />
      </el-select>
      <template v-if="admin">
        <el-select v-model="form.scope"><el-option value="all" label="全部范围" /><el-option value="user" label="用户"/><el-option value="platform" label="平台"/></el-select>
        <el-input v-model="form.target_user_id" :disabled="form.scope === 'platform'" placeholder="指定用户 ID" />
      </template>
    </section>
    <el-button type="primary" :disabled="!!gate || !form.query.trim()" :loading="loading" @click="run">检索</el-button>
    <el-alert v-if="error" type="error" :title="error" :closable="false" />
    <template v-if="result">
      <p>{{ states[result.status] || '检索状态未知' }} · {{ ({ hybrid:'混合召回', dense:'语义召回', bm25:'全文召回', none:'未召回' })[result.retrieval_mode] || '召回状态未知' }}
        · {{ ({ available:'已重排', unavailable:'重排不可用', skipped:'未重排', not_configured:'未配置重排' })[result.rerank_status] || '重排状态未知' }} · {{ result.duration_ms == null ? '耗时未知' : result.duration_ms + ' ms' }}</p>
      <el-alert v-for="w in result.warnings || []" :key="w" :title="w" type="warning" :closable="false"/>
      <article v-for="item in result.hits" :key="item.chunk_uid">
        <el-button type="primary" link @click="selected = item">[{{ item.source_id }}] {{ item.title }} · V{{ item.version_number }}</el-button>
        <p>{{ locator(item.source_locator) }}</p>
        <div>{{ item.content }}{{ item.truncated ? '…' : '' }}</div>
      </article>
    </template>
    <KnowledgeDetail v-if="selected" :id="selected.doc_id" :initial-version="selected.version_id" @close="selected = null"/>
  </el-drawer>
</template>
<style scoped>
.search-intro { margin-bottom:16px; padding:16px; border:1px solid var(--border); border-radius:10px; background:var(--surface-muted); }
.search-intro p { margin:7px 0 0; line-height:1.6; }
section { display:grid; grid-template-columns:1fr 1fr; gap:12px; margin:16px 0 }
article { padding:16px; margin:16px 0; border-radius:10px; background:var(--el-fill-color-lighter); white-space:pre-wrap; overflow-wrap:anywhere }
p { color:var(--text-secondary); font-size:13px }
@media(max-width:480px) { section { grid-template-columns:1fr; } }
</style>
