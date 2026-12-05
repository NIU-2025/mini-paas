<script setup>
import { computed, onMounted, onUnmounted, reactive, ref } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { getAvailableImages } from '../../api/images'
import { getInstances, getInstanceOptions, createInstance, startInstance, stopInstance, restartInstance, deleteInstance, recreateInstance, getInstanceLogs } from '../../api/instances'
import { instancePayload, validInstanceName, validResourceSize } from '../../utils/instances'
import { instanceState, isTransitioning } from '../../utils/lifecycle'
import { getMyResourceQuota } from '../../api/resourceQuotas'
import ResourceQuota from '../../components/ResourceQuota.vue'
import InstanceTerminal from '../../components/InstanceTerminal.vue'
import InstanceActions from '../../components/InstanceActions.vue'

const rows = ref([]), loading = ref(false), error = ref(false), dialog = ref(false), optionsLoading = ref(false), submitting = ref(false)
const images = ref([]), options = ref({ cpu_millicores: [], memory_mib: [], storage_gib: [], minimums: {}, limits: {} })
const form = reactive({ name: '', image_id: null, cpu_millicores: null, memory_mib: null, storage_gib: null })
const detail = ref(null)
const terminalRow = ref(null)
const quota = ref(null)
const quotaReady = computed(() => quota.value && !quota.value.over_quota && quota.value.k8s_sync_status === 'synced' && quota.value.quota_version === quota.value.k8s_synced_version)
async function refreshQuota() { try { quota.value = (await getMyResourceQuota()).data } catch { quota.value = null } }
const recreateId = ref(null), operationId = ref(null), logDialog = ref(false), logRow = ref(null), logLines = ref(200), logs = ref(''), logLoading = ref(false)
let timer, disposed = false
function schedule() {
  clearTimeout(timer)
  if (!disposed && rows.value.some(isTransitioning)) timer = setTimeout(refresh, 5000)
}
async function refresh() {
  if (loading.value) return
  loading.value = true
  try { const result = (await getInstances()).data; if (!disposed) { rows.value = result; error.value = false }; await refreshQuota() } catch { if (!disposed) error.value = true } finally { loading.value = false; schedule() }
}
async function open(row = null) {
  recreateId.value = row?.id ?? null
  dialog.value = true; optionsLoading.value = true
  Object.assign(form, { name: row?.name ?? '', image_id: row?.image_id ?? null, cpu_millicores: row?.cpu_millicores ?? null, memory_mib: row?.memory_mib ?? null, storage_gib: row?.storage_gib ?? null })
  quota.value = null
  try { const [a, b, c] = await Promise.all([getAvailableImages(), getInstanceOptions(), getMyResourceQuota()]); images.value = a.data; options.value = b.data; quota.value = c.data }
  catch { images.value = []; ElMessage.error('无法获取镜像或规格，请重试') } finally { optionsLoading.value = false }
}
async function submit() {
  if (!quotaReady.value) return ElMessage.warning('资源配额正在同步或同步异常，请稍后重试或联系管理员')
  if (!validInstanceName(form.name)) return ElMessage.warning('实例名称须为 1–40 位小写字母、数字或连字符')
  if (!images.value.some(image => image.id === form.image_id)) return ElMessage.warning('请选择有效镜像')
  for (const field of ['cpu_millicores', 'memory_mib', 'storage_gib']) {
    if (!validResourceSize(form[field], options.value.minimums?.[field], options.value.limits?.[field])) return ElMessage.warning('请填写允许范围内的整数资源规格')
  }
  if (form.cpu_millicores > quota.value.cpu.available_millicores || form.memory_mib > quota.value.memory.available_mib || form.storage_gib > quota.value.storage.available_gib) return ElMessage.warning('资源配额不足，请降低申请规格或联系管理员调整配额')
  submitting.value = true
  try {
    const payload = instancePayload(form)
    if (recreateId.value !== null) { const { name, ...spec } = payload; await recreateInstance(recreateId.value, spec) }
    else await createInstance(payload)
    dialog.value = false; ElMessage.success(recreateId.value === null ? '实例创建请求已提交，Pod 正在启动' : '重新创建请求已提交'); await refresh()
  }
  catch (e) {
    const status = e.response?.status
    const messages = { 404: '镜像不存在或已停用', 409: '工作空间未就绪、名称重复或资源额度不足', 422: '实例参数不符合要求', 503: 'Kubernetes API 暂不可用' }
    const codes = { resource_quota_exceeded: '资源配额不足，请降低申请规格或联系管理员调整配额', resource_quota_sync_pending: '资源配额正在同步，请稍后重试', resource_quota_sync_error: '资源配额同步异常，请联系管理员' }
    ElMessage.error(codes[e.response?.data?.detail?.code] || messages[status] || '提交失败，请稍后重试')
    await refreshQuota()
  } finally { submitting.value = false }
}
async function act(row, action) {
  const prompts = {
    stop: `确定停止实例「${row.name}」吗？停止后容器将退出，但工作空间文件会保留，之后可以再次启动。`,
    restart: `确定重启实例「${row.name}」吗？重启期间短暂不可用，工作空间数据会保留。`,
    delete: `确定永久删除实例「${row.name}」吗？将删除 Deployment、Pod、PVC 和实例记录。/workspace 中的代码、模型、数据和文件会永久删除；PV 和底层存储回收取决于 StorageClass 策略。`,
  }
  try {
    if (prompts[action]) await ElMessageBox.confirm(prompts[action], '确认操作', { type: 'warning', confirmButtonText: action === 'delete' ? '永久删除' : '确认' })
    operationId.value = row.id
    await ({ start: startInstance, stop: stopInstance, restart: restartInstance, delete: deleteInstance })[action](row.id)
    ElMessage.success('请求已提交'); await refresh()
  } catch (e) {
    if (e === 'cancel' || e === 'close') return
    ElMessage.error(({ 404: '实例不存在', 409: '当前状态不允许该操作，请刷新', 503: 'Kubernetes 服务暂不可用' })[e.response?.status] || '操作失败，请稍后重试')
    await refresh()
  } finally { operationId.value = null }
}
async function showLogs(row) { logRow.value = row; logs.value = ''; logLines.value = Math.min(200, options.value.log_max_tail_lines ?? 500); logDialog.value = true; await loadLogs() }
async function loadLogs() {
  if (!logRow.value) return
  logLoading.value = true
  try { logs.value = (await getInstanceLogs(logRow.value.id, logLines.value)).data.logs || '' }
  catch (e) { ElMessage.error(e.response?.status === 409 ? '当前没有可读取日志的 Pod' : '日志读取失败') } finally { logLoading.value = false }
}
onMounted(async () => {
  try { options.value = (await getInstanceOptions()).data } catch { /* creation dialog retries */ }
  await refresh()
})
onUnmounted(() => { disposed = true; clearTimeout(timer) })
</script>
<template>
  <main><div class="page-heading"><div><div class="page-eyebrow">WORKSPACE / INSTANCES</div><h1>我的实例</h1><p>创建和管理您的容器实例及工作空间。</p></div><div class="page-actions"><el-button :loading="loading" @click="refresh">刷新</el-button><el-button type="primary" @click="open()">＋ 创建实例</el-button></div></div>
    <el-alert v-if="error" title="加载失败，保留上一次成功数据；请点击刷新重试" type="error" :closable="false" />
    <div class="table-surface instance-table"><div class="table-heading"><div><h2>实例列表</h2><p>查看实例状态、资源规格与运行信息</p></div><span>{{ error && !rows.length ? '暂不可用' : `${rows.length} 个实例` }}</span></div><el-table v-loading="loading" :data="rows" :empty-text="error ? '数据加载失败，请刷新重试' : '暂无实例，创建一个开始使用'">
      <el-table-column prop="name" label="实例名称" min-width="120" /><el-table-column prop="image_name" label="镜像" min-width="120" />
      <el-table-column label="CPU / 内存 / 存储" min-width="180"><template #default="{row}">{{ row.cpu_millicores }}m / {{ row.memory_mib }}Mi / {{ row.storage_gib }}Gi</template></el-table-column>
      <el-table-column prop="creation_status" label="创建状态" min-width="110" /><el-table-column prop="pod_phase" label="Pod 状态" min-width="100" />
      <el-table-column label="实例状态" min-width="150"><template #default="{row}"><span class="state-label" :class="{ success: row.pod_ready && row.desired_state === 'running' && row.operation_status === 'idle', danger: row.creation_status === 'failed' }"><i></i>{{ instanceState(row) }}</span></template></el-table-column>
      <el-table-column prop="desired_state" label="期望" min-width="90" /><el-table-column prop="operation_error_code" label="操作错误" min-width="120" />
      <el-table-column label="Ready" width="80"><template #default="{row}">{{ row.pod_ready ? '是' : '否' }}</template></el-table-column>
      <el-table-column prop="node_name" label="Node" min-width="120" /><el-table-column prop="restart_count" label="重启" width="70" />
      <el-table-column prop="container_waiting_reason" label="等待原因" min-width="150" /><el-table-column prop="created_at" label="创建时间" min-width="180" />
      <el-table-column label="操作" min-width="170" fixed="right"><template #default="{row}"><InstanceActions :row="row" :busy="operationId === row.id" @detail="detail = row" @terminal="terminalRow = row" @action="action => act(row, action)" @logs="showLogs(row)" @recreate="open(row)" /></template></el-table-column>
    </el-table></div>
    <div class="instance-cards" v-loading="loading"><div v-if="!loading && !rows.length && !error" class="table-surface empty-hint">暂无实例，创建一个开始使用</div><article v-for="row in rows" :key="row.id" class="instance-card"><div class="instance-card-top"><div><strong>{{ row.name }}</strong><p>{{ row.image_name }}</p></div><span class="state-label" :class="{ success: row.pod_ready && row.desired_state === 'running' && row.operation_status === 'idle', danger: row.creation_status === 'failed' }"><i></i>{{ instanceState(row) }}</span></div><div class="instance-spec"><div><small>CPU</small><b>{{ row.cpu_millicores }}m</b></div><div><small>内存</small><b>{{ row.memory_mib }}Mi</b></div><div><small>存储</small><b>{{ row.storage_gib }}Gi</b></div></div><details><summary>运行信息</summary><div class="instance-info"><p>创建状态：{{ row.creation_status }}</p><p>Pod 状态：{{ row.pod_phase }} · Ready：{{ row.pod_ready ? '是' : '否' }}</p><p>期望状态：{{ row.desired_state }} · 重启次数：{{ row.restart_count }}</p><p>节点：{{ row.node_name || '暂无' }}</p><p>等待原因：{{ row.container_waiting_reason || '无' }}</p><p>操作错误：{{ row.operation_error_code || '无' }}</p><p>创建时间：{{ row.created_at }}</p></div></details><div class="instance-card-actions"><InstanceActions :row="row" :busy="operationId === row.id" @detail="detail = row" @terminal="terminalRow = row" @action="action => act(row, action)" @logs="showLogs(row)" @recreate="open(row)" /></div></article></div>
    <el-dialog v-model="dialog" :title="recreateId === null ? '创建实例' : '重新创建失败实例'" width="min(520px, 95vw)"><p>实例将自动创建在当前账号的工作空间中。</p><p v-if="recreateId !== null">重新创建将使用空的工作目录，失败尝试的数据不会保留。</p><p>CPU：1000m = 1 核；内存：1024Mi = 1Gi。存储以 Gi 为单位。</p><ResourceQuota v-if="quota" :quota="quota" /><el-alert v-if="!optionsLoading && !quotaReady" title="资源配额正在同步、同步异常或无法获取，请稍后重试或联系管理员" type="warning" :closable="false" />
      <el-form label-position="top" v-loading="optionsLoading"><el-form-item label="实例名称"><el-input v-model="form.name" maxlength="40" :disabled="recreateId !== null" /></el-form-item>
        <el-form-item label="容器镜像"><el-select v-model="form.image_id" placeholder="选择镜像"><el-option v-for="image in images" :key="image.id" :value="image.id" :label="`${image.display_name} · ${image.image_ref}${image.description ? ' · ' + image.description : ''}`" /></el-select><p v-if="!optionsLoading && !images.length">暂无可用镜像，请联系管理员。</p></el-form-item>
        <el-form-item :label="`CPU（m，${options.minimums?.cpu_millicores ?? '—'}–${options.limits?.cpu_millicores ?? '—'}）`"><el-input v-model.number="form.cpu_millicores" type="number" step="1" :min="options.minimums?.cpu_millicores" :max="options.limits?.cpu_millicores" placeholder="手动输入整数" /><el-select v-model="form.cpu_millicores" placeholder="或选择预设"><el-option v-for="n in options.cpu_millicores" :key="n" :value="n" :label="`${n}m`" /></el-select></el-form-item>
        <el-form-item :label="`Memory（Mi，${options.minimums?.memory_mib ?? '—'}–${options.limits?.memory_mib ?? '—'}）`"><el-input v-model.number="form.memory_mib" type="number" step="1" :min="options.minimums?.memory_mib" :max="options.limits?.memory_mib" placeholder="手动输入整数" /><el-select v-model="form.memory_mib" placeholder="或选择预设"><el-option v-for="n in options.memory_mib" :key="n" :value="n" :label="`${n}Mi`" /></el-select></el-form-item>
        <el-form-item :label="`工作空间存储（Gi，${options.minimums?.storage_gib ?? '—'}–${options.limits?.storage_gib ?? '—'}）`"><el-input v-model.number="form.storage_gib" type="number" step="1" :min="options.minimums?.storage_gib" :max="options.limits?.storage_gib" placeholder="手动输入整数" /><el-select v-model="form.storage_gib" placeholder="或选择预设"><el-option v-for="n in options.storage_gib" :key="n" :value="n" :label="`${n}Gi`" /></el-select></el-form-item></el-form>
      <template #footer><el-button @click="dialog = false">取消</el-button><el-button type="primary" :disabled="optionsLoading || !images.length || !quotaReady" :loading="submitting" @click="submit">提交</el-button></template>
    </el-dialog>
    <el-dialog class="terminal-dialog" :model-value="!!terminalRow" :title="`终端：${terminalRow?.name || ''}`" width="min(1000px, 95vw)" destroy-on-close @close="terminalRow = null"><InstanceTerminal v-if="terminalRow" :instance-id="terminalRow.id" /></el-dialog>
    <el-dialog :model-value="!!detail" title="实例详情" @close="detail = null"><template v-if="detail"><p>实例：{{ detail.name }}</p><p>镜像快照：{{ detail.image_ref }}</p><p>创建状态：{{ detail.creation_status }} {{ detail.failure_code || '' }}</p><p>Pod：{{ detail.pod_name || '暂无' }} · {{ detail.pod_phase }} · Ready：{{ detail.pod_ready ? '是' : '否' }}</p><p>等待原因：{{ detail.container_waiting_reason || '无' }}；终止原因：{{ detail.container_terminated_reason || '无' }}</p></template></el-dialog>
    <el-dialog v-model="logDialog" title="最近日志" width="min(900px, 95vw)"><p>Pod：{{ logRow?.pod_name }}</p><el-select v-model="logLines" style="width: 150px"><el-option v-for="n in [...new Set([100, 200, 500, options.log_max_tail_lines ?? 500])].filter(n => n <= (options.log_max_tail_lines ?? 500))" :key="n" :label="`${n} 行`" :value="n" /></el-select><el-button :loading="logLoading" @click="loadLogs">刷新日志</el-button><pre v-loading="logLoading">{{ logs || '当前暂无日志' }}</pre></el-dialog>
  </main>
</template>
<style scoped>
.page-eyebrow{font-size:10px;font-weight:700;letter-spacing:.12em;color:#90a0b9;margin-bottom:9px}.el-alert{margin-bottom:16px}.table-heading{display:flex;align-items:center;justify-content:space-between;padding:22px 24px}.table-heading h2{margin:0;font-size:15px}.table-heading p{margin:7px 0 0;color:#96a2b3;font-size:12px}.table-heading>span{font-size:12px;color:#92a0b3}.state-label{display:inline-flex;align-items:center;gap:6px;padding:5px 8px;border-radius:6px;background:#f4f6f9;color:#708096;font-size:11px;white-space:nowrap}.state-label i{width:6px;height:6px;border-radius:50%;background:#9aa6b6}.state-label.success{background:#edf9f1;color:#25824c}.state-label.success i{background:#36a469}.state-label.danger{background:#fff1f1;color:#c65c5c}.state-label.danger i{background:#d87373}.instance-cards{display:none}.el-select{width:100%}pre{white-space:pre-wrap;max-height:55vh;overflow:auto;background:#f5f5f5;padding:12px}
@media(max-width:767px){.instance-table{display:none}.instance-cards{display:grid;gap:12px}.instance-card{background:#fff;border:1px solid var(--border);border-radius:10px;padding:18px}.instance-card-top{display:flex;align-items:flex-start;justify-content:space-between;gap:10px}.instance-card-top strong{font-size:15px}.instance-card-top p{font-size:12px;color:var(--text-secondary);margin:6px 0 0}.instance-spec{display:grid;grid-template-columns:repeat(3,1fr);gap:8px;padding:18px 0;margin:16px 0;border-top:1px solid #eef1f6;border-bottom:1px solid #eef1f6}.instance-spec small,.instance-spec b{display:block}.instance-spec small{color:#98a5b6;font-size:11px;margin-bottom:6px}.instance-spec b{font-weight:600;font-size:13px}.instance-card summary{font-size:12px;color:var(--text-secondary);cursor:pointer}.instance-info{font-size:12px;color:var(--text-secondary);overflow-wrap:anywhere}.instance-card-actions{margin-top:18px}}
</style>
