<script setup>
import { computed, onMounted, reactive, ref, watch } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import api from '../api/client'
import { useUserStore } from '../stores/user'
import PlatformEmbedding from '../components/PlatformEmbedding.vue'

const kinds = [{ key: 'llm', title: '大语言模型', protocol: 'openai_chat' },
  { key: 'reranker', title: '重排序模型', protocol: 'generic' }]
const selected = ref('llm')
const user = useUserStore()
const isAdmin = computed(() => user.hasRole('admin'))
watch(isAdmin, allowed => {
  if (!allowed && selected.value === 'embedding') selected.value = 'llm'
})
const forms = reactive({}), status = reactive({}), busy = ref(''), loading = ref(false)
for (const { key, protocol } of kinds) forms[key] = { service_name: '', protocol, endpoint: '', model_name: '',
  api_key: '', key_action: 'keep', enabled: false, max_output_tokens: null }
async function load(only = '') {
  loading.value = true
  try {
    const { data } = await api.get('/model-services/personal')
    for (const { key, protocol } of kinds) {
      if (only && only !== key) continue
      status[key] = data[key]
      const item = data[key] || {}
      Object.assign(forms[key], { service_name: item.service_name || '', protocol,
        endpoint: item.endpoint || '', model_name: item.model_name || '', enabled: !!item.enabled,
        max_output_tokens: item.max_output_tokens || null, api_key: '', key_action: item.has_key ? 'keep' : 'replace' })
    }
  } catch { ElMessage.error('无法加载模型配置') } finally { loading.value = false }
}
function errorMessage(error) { return typeof error.response?.data?.detail === 'string' ? error.response.data.detail : '操作失败，请稍后重试' }
async function save(key) {
  busy.value = key + '-save'
  try {
    const payload = { ...forms[key] }
    if (payload.key_action !== 'replace') payload.api_key = ''
    if (payload.key_action === 'clear') payload.enabled = false
    if (key === 'reranker') payload.max_output_tokens = null
    status[key] = (await api.put(`/model-services/personal/${key}`, payload)).data
    Object.assign(forms[key], { api_key: '', enabled: status[key].enabled, key_action: status[key].has_key ? 'keep' : 'replace' })
    ElMessage.success('已保存')
  } catch (error) { ElMessage.error(errorMessage(error)) } finally { busy.value = '' }
}
async function test(key) {
  try { await ElMessageBox.confirm('将使用固定短文本调用已保存的服务，可能产生供应商费用。', '测试连接', { type: 'warning' }) }
  catch { return }
  busy.value = key + '-test'
  try { await api.post(`/model-services/personal/${key}/test`, null, { timeout: 20000 }); ElMessage.success('连接及协议测试通过') }
  catch (error) { ElMessage.error(errorMessage(error)) } finally { busy.value = '' }
}
async function remove(key) {
  try { await ElMessageBox.confirm('删除后相关运行将无法继续使用该配置。', '删除模型配置', { type: 'warning' }) }
  catch { return }
  busy.value = key + '-delete'
  try { await api.delete(`/model-services/personal/${key}`); ElMessage.success('已删除'); await load(key) }
  catch (error) { ElMessage.error(errorMessage(error)) } finally { busy.value = '' }
}
onMounted(load)
</script>
<template>
  <main class="model-services" v-loading="loading">
    <header>
      <h1>模型服务</h1>
      <p v-if="isAdmin && selected === 'embedding'">平台向量模型由管理员统一配置，用于知识库索引和检索。</p>
      <p v-else>个人模型配置仅供本人使用。服务商可能按调用量计费。</p>
    </header>
    <el-card class="model-card">
      <template #header>
        <div class="card-header">
          <el-radio-group v-model="selected" aria-label="模型类型">
            <el-radio-button v-for="item in kinds" :key="item.key" :value="item.key">{{ item.title }}</el-radio-button>
            <el-radio-button v-if="isAdmin" value="embedding">平台向量模型</el-radio-button>
          </el-radio-group>
          <el-tag v-if="selected !== 'embedding'" :type="status[selected]?.configured ? 'success' : 'info'">{{ status[selected]?.configured ? '已启用' : '未配置或未启用' }}</el-tag>
        </div>
      </template>
      <section v-if="selected !== 'embedding'" :key="selected">
        <p v-if="selected === 'reranker'">支持 generic 重排序协议。检索时，问题和您有权访问的候选片段会发送至此服务。</p>
        <p v-else>支持 OpenAI 兼容 Chat API，Agent 需要服务支持工具调用。</p>
        <el-form class="personal-form" label-position="top" @submit.prevent>
          <el-form-item label="服务名称"><el-input v-model="forms[selected].service_name" maxlength="128" /></el-form-item>
          <el-form-item :label="selected === 'llm' ? 'Base URL' : '完整 API 地址'"><el-input v-model="forms[selected].endpoint" placeholder="https://..." /></el-form-item>
          <el-form-item label="模型名称"><el-input v-model="forms[selected].model_name" /></el-form-item>
          <el-form-item v-if="selected === 'llm'" label="最大输出 Token（可选）"><el-input-number v-model="forms.llm.max_output_tokens" :min="1" :max="65536" /></el-form-item>
          <el-form-item class="key-field" :label="status[selected]?.has_key ? 'API Key（已配置）' : 'API Key（未配置）'">
            <el-radio-group v-model="forms[selected].key_action"><el-radio v-if="status[selected]?.has_key" value="keep">保留</el-radio><el-radio value="replace">替换</el-radio><el-radio v-if="status[selected]?.has_key" value="clear">清除</el-radio></el-radio-group>
            <el-input v-if="forms[selected].key_action === 'replace'" v-model="forms[selected].api_key" type="password" show-password autocomplete="new-password" />
          </el-form-item>
          <el-form-item label="启用"><el-switch v-model="forms[selected].enabled" :disabled="forms[selected].key_action === 'clear'" /></el-form-item>
          <el-space class="form-actions" wrap><el-button type="primary" :loading="busy === selected + '-save'" :disabled="!!busy" @click="save(selected)">保存</el-button><el-button :loading="busy === selected + '-test'" :disabled="!!busy || !status[selected]?.configured" @click="test(selected)">测试已保存配置</el-button><el-button type="danger" plain :disabled="!!busy || !status[selected]?.id" @click="remove(selected)">删除</el-button></el-space>
        </el-form>
      </section>
      <KeepAlive>
        <PlatformEmbedding v-if="isAdmin && selected === 'embedding'" />
      </KeepAlive>
    </el-card>
  </main>
</template>
<style scoped>
.model-services {
  --gap: clamp(10px, 2dvh, 20px);
  height: 100%;
  max-width: 1080px;
  margin-inline: auto;
  display: flex;
  flex-direction: column;
  gap: var(--gap);
  container-type: inline-size;
}
.model-services h1 { margin: 0; font-size: clamp(24px, 3.6dvh, 32px); }
.model-services p { margin: 0; font-size: 14px; color: var(--text-secondary); line-height: 1.5; }
.model-services header { display: flex; align-items: baseline; flex-wrap: wrap; gap: 4px 18px; }
.model-card { display: flex; flex-direction: column; min-height: 0; }
.model-card :deep(.el-card__header) { padding: var(--gap) 22px; }
.model-card :deep(.el-card__body) { overflow: auto; padding: var(--gap) 22px; }
.model-card :deep(.el-form) { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: var(--gap) 24px; margin-top: var(--gap); }
.model-card :deep(.el-form-item) { margin-bottom: 0; min-width: 0; }
.model-card :deep(.el-form-item .el-form-item__label) { margin-bottom: 4px; line-height: 20px; }
.model-card :deep(.el-input-number) { width: 100%; }
.key-field :deep(.el-input) { flex: 1 1 140px; }
.key-field :deep(.el-radio) { margin-right: 14px; }
.form-actions { grid-column: 1 / -1; }
.card-header { display: flex; flex-wrap: wrap; gap: 12px; justify-content: space-between; align-items: center; }
@media (max-height: 720px) {
  .model-services { --gap: 9px; }
}
@container (max-width: 640px) {
  .model-services header { display: block; }
  .model-services p { font-size: 13px; }
  .model-card :deep(.el-card__header), .model-card :deep(.el-card__body) { padding: 10px 12px; }
  .model-card :deep(.el-form) { grid-template-columns: minmax(0, 1fr); gap: 9px; }
  .card-header { gap: 6px; }
  .card-header .el-radio-group { width: 100%; flex-wrap: nowrap; }
  .card-header :deep(.el-radio-button) { flex: 1 1 auto; }
  .card-header :deep(.el-radio-button__inner) { width: 100%; padding-inline: 5px; font-size: 12px; }
}
</style>
