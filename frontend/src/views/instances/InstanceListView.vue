<script setup>
import { onMounted, reactive, ref } from 'vue'
import { ElMessage } from 'element-plus'
import { getAvailableImages } from '../../api/images'
import { getInstances, getInstanceOptions, createInstance } from '../../api/instances'
import { instancePayload, validInstanceName, validResourceSize } from '../../utils/instances'

const rows = ref([]), loading = ref(false), error = ref(false), dialog = ref(false), optionsLoading = ref(false), submitting = ref(false)
const images = ref([]), options = ref({ cpu_millicores: [], memory_mib: [], storage_gib: [], minimums: {}, limits: {} })
const form = reactive({ name: '', image_id: null, cpu_millicores: null, memory_mib: null, storage_gib: null })
const detail = ref(null)
async function refresh() {
  if (loading.value) return
  loading.value = true
  try { rows.value = (await getInstances()).data; error.value = false } catch { error.value = true } finally { loading.value = false }
}
async function open() {
  dialog.value = true; optionsLoading.value = true
  Object.assign(form, { name: '', image_id: null, cpu_millicores: null, memory_mib: null, storage_gib: null })
  try { const [a, b] = await Promise.all([getAvailableImages(), getInstanceOptions()]); images.value = a.data; options.value = b.data }
  catch { images.value = []; ElMessage.error('无法获取镜像或规格，请重试') } finally { optionsLoading.value = false }
}
async function submit() {
  if (!validInstanceName(form.name)) return ElMessage.warning('实例名称须为 1–40 位小写字母、数字或连字符')
  if (!images.value.some(image => image.id === form.image_id)) return ElMessage.warning('请选择有效镜像')
  for (const field of ['cpu_millicores', 'memory_mib', 'storage_gib']) {
    if (!validResourceSize(form[field], options.value.minimums?.[field], options.value.limits?.[field])) return ElMessage.warning('请填写允许范围内的整数资源规格')
  }
  submitting.value = true
  try { await createInstance(instancePayload(form)); dialog.value = false; ElMessage.success('实例创建请求已提交，Pod 正在启动'); await refresh() }
  catch (e) {
    const status = e.response?.status
    const messages = { 404: '镜像不存在或已停用', 409: '工作空间未就绪、名称重复或资源额度不足', 422: '实例参数不符合要求', 503: 'Kubernetes API 暂不可用' }
    ElMessage.error(messages[status] || '提交失败，请稍后重试')
  } finally { submitting.value = false }
}
onMounted(refresh)
</script>
<template>
  <main><p><router-link to="/">返回首页</router-link></p><h1>我的实例</h1>
    <el-button type="primary" @click="open">创建实例</el-button><el-button :loading="loading" @click="refresh">刷新</el-button>
    <el-alert v-if="error" title="加载失败，保留上一次成功数据；请点击刷新重试" type="error" :closable="false" />
    <el-table v-loading="loading" :data="rows">
      <el-table-column prop="name" label="实例名称" min-width="120" /><el-table-column prop="image_name" label="镜像" min-width="120" />
      <el-table-column label="CPU / 内存 / 存储" min-width="180"><template #default="{row}">{{ row.cpu_millicores }}m / {{ row.memory_mib }}Mi / {{ row.storage_gib }}Gi</template></el-table-column>
      <el-table-column prop="creation_status" label="创建状态" min-width="110" /><el-table-column prop="pod_phase" label="Pod 状态" min-width="100" />
      <el-table-column label="Ready" width="80"><template #default="{row}">{{ row.pod_ready ? '是' : '否' }}</template></el-table-column>
      <el-table-column prop="node_name" label="Node" min-width="120" /><el-table-column prop="restart_count" label="重启" width="70" />
      <el-table-column prop="container_waiting_reason" label="等待原因" min-width="150" /><el-table-column prop="created_at" label="创建时间" min-width="180" />
      <el-table-column label="操作" width="80"><template #default="{row}"><el-button link @click="detail = row">详情</el-button></template></el-table-column>
    </el-table>
    <el-dialog v-model="dialog" title="创建实例" width="min(520px, 95vw)"><p>实例将自动创建在当前账号的工作空间中。</p><p>CPU：1000m = 1 核；内存：1024Mi = 1Gi。存储以 Gi 为单位。</p>
      <el-form label-position="top" v-loading="optionsLoading"><el-form-item label="实例名称"><el-input v-model="form.name" maxlength="40" /></el-form-item>
        <el-form-item label="容器镜像"><el-select v-model="form.image_id" placeholder="选择镜像"><el-option v-for="image in images" :key="image.id" :value="image.id" :label="`${image.display_name} · ${image.image_ref}${image.description ? ' · ' + image.description : ''}`" /></el-select><p v-if="!optionsLoading && !images.length">暂无可用镜像，请联系管理员。</p></el-form-item>
        <el-form-item :label="`CPU（m，${options.minimums?.cpu_millicores ?? '—'}–${options.limits?.cpu_millicores ?? '—'}）`"><el-input v-model.number="form.cpu_millicores" type="number" step="1" :min="options.minimums?.cpu_millicores" :max="options.limits?.cpu_millicores" placeholder="手动输入整数" /><el-select v-model="form.cpu_millicores" placeholder="或选择预设"><el-option v-for="n in options.cpu_millicores" :key="n" :value="n" :label="`${n}m`" /></el-select></el-form-item>
        <el-form-item :label="`Memory（Mi，${options.minimums?.memory_mib ?? '—'}–${options.limits?.memory_mib ?? '—'}）`"><el-input v-model.number="form.memory_mib" type="number" step="1" :min="options.minimums?.memory_mib" :max="options.limits?.memory_mib" placeholder="手动输入整数" /><el-select v-model="form.memory_mib" placeholder="或选择预设"><el-option v-for="n in options.memory_mib" :key="n" :value="n" :label="`${n}Mi`" /></el-select></el-form-item>
        <el-form-item :label="`工作空间存储（Gi，${options.minimums?.storage_gib ?? '—'}–${options.limits?.storage_gib ?? '—'}）`"><el-input v-model.number="form.storage_gib" type="number" step="1" :min="options.minimums?.storage_gib" :max="options.limits?.storage_gib" placeholder="手动输入整数" /><el-select v-model="form.storage_gib" placeholder="或选择预设"><el-option v-for="n in options.storage_gib" :key="n" :value="n" :label="`${n}Gi`" /></el-select></el-form-item></el-form>
      <template #footer><el-button @click="dialog = false">取消</el-button><el-button type="primary" :disabled="optionsLoading || !images.length" :loading="submitting" @click="submit">提交</el-button></template>
    </el-dialog>
    <el-dialog :model-value="!!detail" title="实例详情" @close="detail = null"><template v-if="detail"><p>实例：{{ detail.name }}</p><p>镜像快照：{{ detail.image_ref }}</p><p>创建状态：{{ detail.creation_status }} {{ detail.failure_code || '' }}</p><p>Pod：{{ detail.pod_name || '暂无' }} · {{ detail.pod_phase }} · Ready：{{ detail.pod_ready ? '是' : '否' }}</p><p>等待原因：{{ detail.container_waiting_reason || '无' }}；终止原因：{{ detail.container_terminated_reason || '无' }}</p></template></el-dialog>
  </main>
</template>
<style scoped>main{max-width:1450px;margin:40px auto;padding:0 20px}.el-table,.el-alert{margin-top:16px}.el-select{width:100%}</style>
