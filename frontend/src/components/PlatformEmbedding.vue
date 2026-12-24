<script setup>
import { onActivated, onDeactivated, reactive, ref } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { useUserStore } from '../stores/user'
import api from '../api/client'

const admin = useUserStore().hasRole('admin')
const base = '/model-services/embedding'
const status = ref(null), busy = ref(''), preview = ref(null), failure = ref('')
const historyVisible = ref(false)
const form = reactive({ endpoint: '', model: '', dimensions: null, revision: 'default', api_key: '', chunk_limit: null, free_mib: null })
const labels = { queued:'待执行', rebuilding:'重建中', draining:'等待旧任务结束', aligning:'增量对齐', verifying:'校验中',
  switching:'切换中', active:'生效中', retired:'已退役', failed:'失败', cancelled:'已取消', succeeded:'已完成' }
const modes = { initialize:'新建索引', adopt:'接管旧索引', rotate:'仅更新密钥', rebuild:'重建并切换索引' }
const cleanup = { retained:'保留中', pending:'等待清理', cleaned:'清理完成', retry:'清理失败，等待重试' }
const errorText = e => typeof e.response?.data?.detail === 'string' ? e.response.data.detail : '向量服务暂时不可用'
const when = value => value ? new Date(value + 'Z').toLocaleString() : '—'
let timer, visible = false, seq = 0
async function refresh(fill = false) {
  if (!visible) return
  const request = ++seq
  clearTimeout(timer)
  try {
    const { data } = await api.get(base)
    if (request !== seq) return
    status.value = data
    failure.value = ''
    if (fill && data.active) {
      for (const field of ['endpoint','model','dimensions','revision','chunk_limit']) form[field] = data.active[field]
    }
  } catch (e) {
    if (request === seq) failure.value = errorText(e)
  }
  finally {
    if (admin && request === seq) timer = setTimeout(refresh, status.value?.job_id ? 4000 : 30000)
  }
}
async function check(action, adopt = false) {
  busy.value = adopt ? 'adopt' : action
  try {
    const payload = adopt ? { adopt: true } : { ...form, chunk_limit: form.chunk_limit || null, free_mib: form.free_mib || null }
    const { data } = await api.post(base + '/' + action, payload, { timeout: 45000 })
    if (action === 'test') ElMessage.success('连接成功，实际维度 ' + data.dimensions)
    else {
      preview.value = { ...data, free_mib: payload.free_mib }
      form.api_key = ''
    }
  } catch (e) { ElMessage.error(errorText(e)) }
  finally { busy.value = '' }
}
async function change(row, action) {
  if (action !== 'confirm') {
    const text = { cancel:'取消本次迁移并继续使用旧索引？', retry:'重新验证并继续此任务？可能产生向量调用费用。', cleanup:'确认永久删除该代际的向量集合？原始文档将保留。' }
    try { await ElMessageBox.confirm(text[action], '平台向量模型', { type:'warning' }) } catch { return }
  }
  busy.value = action
  try {
    await api.post(base + '/' + row.id + '/' + action, null, {
      params: { free_mib: (action === 'confirm' ? row.free_mib : form.free_mib) || undefined }, timeout: 60000 })
    preview.value = null
    ElMessage.success('已提交')
    await refresh(true)
  } catch (e) { ElMessage.error(errorText(e)) } finally { busy.value = '' }
}
onActivated(() => {
  visible = true
  refresh(!status.value)
})
onDeactivated(() => {
  visible = false
  seq++
  clearTimeout(timer)
})
</script>

<template>
  <div class="platform">
    <div class="heading">
      <p v-if="status">{{ status.configured ? '已配置' : '未接管或配置不可用' }}</p>
      <p v-else>{{ failure ? '无法加载向量模型状态' : '正在加载向量模型状态…' }}</p>
      <el-space>
        <el-button v-if="admin && status" type="primary" plain @click="historyVisible = true">
          {{ status.job_id ? '迁移进度' : '迁移记录' }}
        </el-button>
        <el-button text type="primary" @click="refresh(!status)">刷新</el-button>
      </el-space>
    </div>
    <el-alert v-if="failure" :title="failure" type="error" :closable="false" />
    <el-alert v-if="status?.frozen" title="正在对齐和校验索引，暂停知识库写入，旧索引仍可查询。" type="warning" :closable="false" />
    <template v-if="admin && status">
      <p v-if="status.active">当前生效 #{{ status.active.id }} · {{ status.active.model }} · {{ status.active.revision }} · {{ status.active.dimensions }} 维 · 密钥版本 {{ status.active.key_version }} · {{ status.active.collection }}</p>
      <p>支持 OpenAI 兼容 /embeddings。测试和预览会向供应商发送固定短文本，可能产生费用。首次升级请先接管已登记的集合。</p>
      <el-form class="embedding-form" label-position="top" :disabled="!!busy || !!status.job_id" @submit.prevent>
        <el-form-item class="wide" label="供应商 Base URL"><el-input v-model.trim="form.endpoint" placeholder="https://…/v1" /></el-form-item>
        <el-form-item label="模型名称"><el-input v-model.trim="form.model" maxlength="255" /></el-form-item>
        <el-form-item label="Revision"><el-input v-model.trim="form.revision" maxlength="128" /></el-form-item>
        <el-form-item label="向量维度"><el-input-number v-model="form.dimensions" :min="1" :max="65536" :precision="0" /></el-form-item>
        <el-form-item label="分块 Token 上限"><el-input-number v-model="form.chunk_limit" :min="16" :max="65536" :precision="0" placeholder="复用原分块" /></el-form-item>
        <el-form-item class="wide" label="API Key"><el-input v-model="form.api_key" type="password" show-password autocomplete="new-password" placeholder="地址不变时留空保留，输入新值替换" /></el-form-item>
        <el-form-item class="disk" label="Qdrant 卷实测空闲 MiB（监控缺失时填写）"><el-input-number v-model="form.free_mib" :min="1" :precision="0" /></el-form-item>
        <el-space class="actions" wrap>
          <el-button v-if="!status.active" :loading="busy === 'adopt'" @click="check('preview',true)">核验并接管旧索引</el-button>
          <el-button :loading="busy === 'test'" @click="check('test')">测试连接</el-button>
          <el-button type="primary" :loading="busy === 'preview'" @click="check('preview')">测试并预览变更</el-button>
        </el-space>
      </el-form>
      <el-dialog v-model="historyVisible" title="索引迁移记录" width="min(92vw,720px)" append-to-body>
        <p v-if="!status.history?.length">暂无迁移记录</p>
        <section v-for="row in status.history" :key="row.id">
        <div class="heading"><strong>#{{ row.id }} · {{ modes[row.mode] }} · {{ row.model }} / {{ row.dimensions }} 维</strong>
          <el-tag :type="row.status === 'failed' ? 'danger' : row.status === 'active' ? 'success' : 'info'">{{ labels[row.status] }}</el-tag></div>
        <p>开始 {{ when(row.started_at || row.created_at) }} · 文档 {{ row.done_docs }}/{{ row.documents }} · 分块 {{ row.done_chunks }}/{{ row.chunks }} · 失败 {{ row.failures }} 次</p>
        <el-progress v-if="row.id === status.job_id" :percentage="Math.min(100, Math.round(row.done_chunks * 100 / (row.chunks || 1)))" />
        <p v-if="row.cleanup_state">{{ cleanup[row.cleanup_state] }} {{ row.cleanup_after ? ' · ' + when(row.cleanup_after) : '' }}</p>
        <el-alert v-if="row.error" :title="row.error" type="warning" :closable="false" />
        <el-button v-if="row.id === status.job_id" :disabled="!!busy || status.cancelling" @click="change(row,'cancel')">{{ status.cancelling ? '正在取消' : '取消迁移' }}</el-button>
        <el-button v-if="['failed','cancelled'].includes(row.status) && row.has_key && row.source_id === (status.active?.id ?? null)" :disabled="!!busy || !!status.job_id" @click="change(row,'retry')">重试</el-button>
        <el-button v-if="row.cleanup_state === 'retry' || (row.cleanup_state === 'retained' && row.status !== 'retired' && row.mode !== 'adopt')" type="danger" plain :disabled="!!busy" @click="change(row,'cleanup')">{{ row.status === 'retired' ? '重试清理旧索引' : '清理临时索引' }}</el-button>
        </section>
      </el-dialog>
    </template>
    <el-dialog v-if="preview" :model-value="true" :title="modes[preview.mode]" width="min(92vw,540px)" @close="preview = null">
      <p>当前 {{ status.active?.model || '未接管' }} {{ status.active?.dimensions || '' }}</p>
      <p>目标 {{ preview.model }} · {{ preview.revision }} · {{ preview.dimensions }} 维<br>{{ preview.endpoint }}</p>
      <p>涉及 {{ preview.documents }} 份文档、{{ preview.chunks }} 个原分块。预览 30 分钟内有效。</p>
      <p v-if="preview.required_bytes">预计额外需要至少 {{ Math.ceil(preview.required_bytes / 1048576) }} MiB，可用 {{ Math.floor(preview.available_bytes / 1048576) }} MiB。迁移期间会同时保存两份索引，授权范围内的全平台文档将发送至目标供应商重算，费用与耗时取决于数据量和服务速度。请保持旧服务可用。最终对齐和校验期间会暂停写入。</p>
      <p v-else-if="preview.mode === 'rotate'">确认供应商和向量空间保持不变，仅更新密钥。</p>
      <p v-else>核验所有保留版本和权限后登记原集合。校验期间暂停写入。</p>
      <template #footer><el-button @click="preview = null">返回</el-button><el-button type="primary" :loading="!!busy" @click="change(preview,'confirm')">确认{{ modes[preview.mode] }}</el-button></template>
    </el-dialog>
  </div>
</template>

<style scoped>
.heading { display:flex; align-items:center; justify-content:space-between; gap:10px; flex-wrap:wrap }
.actions { grid-column: 1 / -1; }
@container (min-width: 780px) {
  .platform .embedding-form.el-form { grid-template-columns: repeat(3, minmax(0, 1fr)); }
  .wide { grid-column: span 2; }
}
@container (min-width: 320px) and (max-width: 640px) {
  .platform .embedding-form.el-form { grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 8px; }
  .wide, .disk { grid-column: 1 / -1; }
  .platform p { font-size: 13px; line-height: 1.45; }
  .platform :deep(.el-input-number .el-input__inner) { font-size: 12px; }
  .platform :deep(.el-button) { padding-inline: 8px; font-size: 13px; }
}
section + section { padding-top:18px; margin-top:20px; border-top:1px solid var(--border) }
.platform > p { margin: 6px 0 0; }
.heading p { margin: 0; }
p { color:var(--text-secondary); line-height:1.65; overflow-wrap:anywhere; font-size:14px }
</style>
