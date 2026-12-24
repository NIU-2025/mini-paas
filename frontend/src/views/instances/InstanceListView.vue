<script setup>
import { computed, onMounted, onUnmounted, reactive, ref, watch } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { useRoute, useRouter } from 'vue-router'
import { getAvailableImages } from '../../api/images'
import { getInstances, getInstanceOptions, createInstance, startInstance, stopInstance, restartInstance, deleteInstance, recreateInstance, getInstanceLogs, getInstanceSSH } from '../../api/instances'
import { instanceOperationUncertain, instancePayload, validInstanceName, validResourceSize } from '../../utils/instances'
import { filterInstances, instanceFilter, isTransitioning } from '../../utils/lifecycle'
import { getMyResourceQuota } from '../../api/resourceQuotas'
import { copyText } from '../../utils/clipboard'
import ResourceQuota from '../../components/ResourceQuota.vue'
import InstanceTerminal from '../../components/InstanceTerminal.vue'
import InstanceActions from '../../components/InstanceActions.vue'
import InstanceStatus from '../../components/InstanceStatus.vue'

const rows = ref([]), loading = ref(false), error = ref(false), dialog = ref(false), optionsLoading = ref(false), submitting = ref(false)
const route = useRoute(), router = useRouter()
const statusFilter = computed(() => instanceFilter(route.query.status))
const visibleRows = computed(() => filterInstances(rows.value, statusFilter.value))
function changeStatus(value) {
  const query = { ...route.query }
  if (value === 'all') delete query.status
  else query.status = value
  router.push({ path: '/instances', query })
}
const images = ref([]), options = ref({ cpu_millicores: [], memory_mib: [], storage_gib: [], minimums: {}, limits: {} })
const form = reactive({ name: '', image_id: null, cpu_millicores: null, memory_mib: null, storage_gib: null, ssh_enabled: false })
const selectedImage = computed(() => images.value.find(image => image.id === form.image_id))
watch(() => form.image_id, () => { form.ssh_enabled = false })
const sshDialog = ref(false), sshInfo = ref(null), sshLoading = ref(false), sshVisible = ref(false)
let sshRequest = 0
async function showSSH(row) {
  const request = ++sshRequest; sshInfo.value = null; sshVisible.value = false; sshDialog.value = true; sshLoading.value = true
  try { const result = await getInstanceSSH(row.id); if (request === sshRequest && sshDialog.value) sshInfo.value = result.data }
  catch (error) { if (request === sshRequest) ElMessage.error(error.response?.status === 409 ? '实例未运行或 SSH 尚未就绪' : '无法获取 SSH 连接信息') }
  finally { if (request === sshRequest) sshLoading.value = false }
}
function closeSSH() { sshRequest++; sshInfo.value = null; sshVisible.value = false; sshLoading.value = false }
async function copySSH(value) { try { await copyText(value); ElMessage.success('已复制') } catch { ElMessage.error('复制失败，请手动选择并复制') } }
const detail = ref(null)
const terminalRow = ref(null)
const quota = ref(null)
const quotaReady = computed(() => quota.value && !quota.value.over_quota && quota.value.k8s_sync_status === 'synced' && quota.value.quota_version === quota.value.k8s_synced_version)
async function refreshQuota() { try { quota.value = (await getMyResourceQuota()).data } catch { quota.value = null } }
const recreateId = ref(null), operatingIds = reactive(new Set()), logDialog = ref(false), logRow = ref(null), logLines = ref(200), logs = ref(''), logLoading = ref(false), logError = ref('')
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
  Object.assign(form, { name: row?.name ?? '', image_id: row?.image_id ?? null, cpu_millicores: row?.cpu_millicores ?? null, memory_mib: row?.memory_mib ?? null, storage_gib: row?.storage_gib ?? null, ssh_enabled: false })
  quota.value = null
  try { const [a, b, c] = await Promise.all([getAvailableImages(), getInstanceOptions(), getMyResourceQuota()]); images.value = a.data; options.value = b.data; quota.value = c.data }
  catch { images.value = []; ElMessage.error('无法获取镜像或规格，请重试') } finally { optionsLoading.value = false }
}
watch(() => route.query.create, value => {
  if (value !== '1') return
  const query = { ...route.query }; delete query.create
  router.replace({ path: '/instances', query })
  if (!dialog.value) open()
}, { immediate: true })
async function submit() {
  if (submitting.value) return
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
    if (instanceOperationUncertain(e)) {
      ElMessage.warning('请求结果暂未确认，请查看实例列表或稍后刷新，避免重复提交。')
      await refresh()
      return
    }
    const messages = { 404: '镜像不存在或已停用', 409: '工作空间未就绪、名称重复或资源额度不足', 422: '实例参数不符合要求' }
    const codes = { resource_quota_exceeded: '资源配额不足，请降低申请规格或联系管理员调整配额', resource_quota_sync_pending: '资源配额正在同步，请稍后重试', resource_quota_sync_error: '资源配额同步异常，请联系管理员' }
    ElMessage.error(codes[e.response?.data?.detail?.code] || messages[status] || '提交失败，请稍后重试')
    await refreshQuota()
  } finally { submitting.value = false }
}
async function act(row, action) {
  if (operatingIds.has(row.id)) return
  operatingIds.add(row.id)
  const prompts = {
    stop: `确定停止实例「${row.name}」吗？停止后容器将退出，但工作空间文件会保留，之后可以再次启动。`,
    restart: `确定重启实例「${row.name}」吗？重启期间短暂不可用，工作空间数据会保留。`,
    delete: `确定永久删除实例「${row.name}」吗？将删除 Deployment、Pod、PVC 和实例记录。/workspace 中的代码、模型、数据和文件会永久删除；PV 和底层存储回收取决于 StorageClass 策略。`,
  }
  try {
    if (prompts[action]) await ElMessageBox.confirm(prompts[action], '确认操作', { type: 'warning', confirmButtonText: action === 'delete' ? '永久删除' : '确认' })
    await ({ start: startInstance, stop: stopInstance, restart: restartInstance, delete: deleteInstance })[action](row.id)
    ElMessage.success('请求已提交'); await refresh()
  } catch (e) {
    if (e === 'cancel' || e === 'close') return
    if (instanceOperationUncertain(e)) ElMessage.warning('操作结果暂未确认，请刷新实例状态后再操作。')
    else ElMessage.error(({ 404: '实例不存在', 409: '当前状态不允许该操作，请刷新' })[e.response.status] || '操作失败，请稍后重试')
    await refresh()
  } finally { operatingIds.delete(row.id) }
}
async function showLogs(row) { logRow.value = row; logs.value = ''; logError.value = ''; logLines.value = Math.min(200, options.value.log_max_tail_lines ?? 500); logDialog.value = true; await loadLogs() }
async function loadLogs() {
  if (!logRow.value) return
  logLoading.value = true
  try { logs.value = (await getInstanceLogs(logRow.value.id, logLines.value)).data.logs || ''; logError.value = '' }
  catch (e) { logError.value = e.response?.status === 409 ? '当前没有可读取日志的 Pod' : '日志读取失败，请重试'; ElMessage.error(logError.value) } finally { logLoading.value = false }
}
onMounted(async () => {
  try { options.value = (await getInstanceOptions()).data } catch { /* creation dialog retries */ }
  await refresh()
})
onUnmounted(() => { disposed = true; clearTimeout(timer); closeSSH() })
</script>
<template>
  <main>
    <div class="page-heading">
      <div>
        <h1>我的实例</h1>
        <p>创建和管理您的容器实例及工作空间。</p>
      </div>
      <div class="page-actions">
        <el-button :loading="loading" @click="refresh">刷新</el-button>
        <el-button type="primary" @click="open()">＋ 创建实例</el-button>
      </div>
    </div>
    <el-alert v-if="error" title="加载失败，保留上一次成功数据；请点击刷新重试" type="error" :closable="false" />
    <nav class="status-filters" aria-label="实例状态筛选">
      <button v-for="item in [{value:'all', label:'全部'}, {value:'running', label:'运行中'}, {value:'stopped', label:'已停止'}, {value:'error', label:'异常'}]" :key="item.value" type="button" :aria-pressed="statusFilter === item.value" :class="{selected: statusFilter === item.value}" @click="changeStatus(item.value)">{{ item.label }}</button>
      <span v-if="!error">{{ visibleRows.length }} / {{ rows.length }} 个实例</span>
    </nav>
    <div class="table-surface instance-table">
      <div class="table-heading">
        <div>
          <h2>实例列表</h2>
          <p>查看实例状态、资源规格与运行信息</p>
        </div>
        <span>{{ error ? '数据暂不可用' : `${visibleRows.length} 个实例` }}</span>
      </div>
      <el-table v-loading="loading" :data="visibleRows" :empty-text="error ? '数据加载失败，请刷新重试' : statusFilter !== 'all' ? '该状态下暂无实例' : '暂无实例，创建一个开始使用'">
        <el-table-column label="实例名称 / 镜像" min-width="190">
          <template #default="{row}">
            <div class="instance-name">
              <strong>{{ row.name }}</strong>
              <small>{{ row.image_name || row.image_ref || '暂无镜像' }}</small>
            </div>
          </template>
        </el-table-column>
        <el-table-column label="资源规格" min-width="180">
          <template #default="{row}">{{ row.cpu_millicores }}m / {{ row.memory_mib }}Mi / {{ row.storage_gib }}Gi</template>
        </el-table-column>
        <el-table-column label="实例状态" min-width="160">
          <template #default="{row}">
            <InstanceStatus :row="row" />
          </template>
        </el-table-column>
        <el-table-column prop="created_at" label="创建时间（UTC）" min-width="170" />
        <el-table-column label="操作" min-width="390">
          <template #default="{row}">
            <InstanceActions :row="row" :busy="operatingIds.has(row.id)" @detail="detail = row" @terminal="terminalRow = row" @ssh="showSSH(row)" @action="action => act(row, action)" @logs="showLogs(row)" @recreate="open(row)" />
          </template>
        </el-table-column>
      </el-table>
    </div>
    <div class="instance-cards" v-loading="loading">
      <div v-if="!loading && !visibleRows.length && !error" class="table-surface empty-hint">{{ statusFilter === 'all' ? '暂无实例，创建一个开始使用' : '该状态下暂无实例' }}</div>
      <article v-for="row in visibleRows" :key="row.id" class="instance-card surface-panel">
        <div class="instance-card-top">
          <div class="instance-name">
            <strong>{{ row.name }}</strong>
            <small>{{ row.image_name || row.image_ref || '暂无镜像' }}</small>
          </div>
          <InstanceStatus :row="row" />
        </div>
        <div class="instance-spec">
          <div>
            <small>CPU</small>
            <b>{{ row.cpu_millicores }}m</b>
          </div>
          <div>
            <small>内存</small>
            <b>{{ row.memory_mib }}Mi</b>
          </div>
          <div>
            <small>存储</small>
            <b>{{ row.storage_gib }}Gi</b>
          </div>
        </div>
        <div class="instance-card-actions">
          <InstanceActions :row="row" :busy="operatingIds.has(row.id)" @detail="detail = row" @terminal="terminalRow = row" @ssh="showSSH(row)" @action="action => act(row, action)" @logs="showLogs(row)" @recreate="open(row)" />
        </div>
      </article>
    </div>
    <el-dialog v-model="dialog" :title="recreateId === null ? '创建实例' : '重新创建失败实例'" width="min(600px, 95vw)" :show-close="!submitting" :close-on-click-modal="!submitting" :close-on-press-escape="!submitting">
      <p>实例将自动创建在当前账号的工作空间中。</p>
      <p v-if="recreateId !== null">重新创建将使用空的工作目录，失败尝试的数据不会保留。</p>
      <p>CPU：1000m = 1 核；内存：1024Mi = 1Gi。存储以 Gi 为单位。</p>
      <ResourceQuota v-if="quota" :quota="quota" />
      <el-alert v-if="!optionsLoading && !quotaReady" title="资源配额正在同步、同步异常或无法获取，请稍后重试或联系管理员" type="warning" :closable="false" />
      <el-form label-position="top" v-loading="optionsLoading">
        <h3 class="form-section-title">基本信息与镜像</h3>
        <el-form-item label="实例名称">
          <el-input v-model="form.name" maxlength="40" :disabled="recreateId !== null" />
        </el-form-item>
        <el-form-item label="容器镜像">
          <el-select v-model="form.image_id" placeholder="选择镜像">
            <el-option v-for="image in images" :key="image.id" :value="image.id" :label="`${image.display_name} · ${image.image_ref}${image.description ? ' · ' + image.description : ''}`" />
          </el-select>
          <p v-if="!optionsLoading && !images.length">暂无可用镜像，请联系管理员。</p>
        </el-form-item>
        <h3 class="form-section-title">资源规格</h3>
        <el-form-item :label="`CPU（m，${options.minimums?.cpu_millicores ?? '—'}–${options.limits?.cpu_millicores ?? '—'}）`">
          <el-input v-model.number="form.cpu_millicores" type="number" step="1" :min="options.minimums?.cpu_millicores" :max="options.limits?.cpu_millicores" placeholder="手动输入整数" />
          <el-select v-model="form.cpu_millicores" placeholder="或选择预设">
            <el-option v-for="n in options.cpu_millicores" :key="n" :value="n" :label="`${n}m`" />
          </el-select>
        </el-form-item>
        <el-form-item :label="`Memory（Mi，${options.minimums?.memory_mib ?? '—'}–${options.limits?.memory_mib ?? '—'}）`">
          <el-input v-model.number="form.memory_mib" type="number" step="1" :min="options.minimums?.memory_mib" :max="options.limits?.memory_mib" placeholder="手动输入整数" />
          <el-select v-model="form.memory_mib" placeholder="或选择预设">
            <el-option v-for="n in options.memory_mib" :key="n" :value="n" :label="`${n}Mi`" />
          </el-select>
        </el-form-item>
        <el-form-item :label="`工作空间存储（Gi，${options.minimums?.storage_gib ?? '—'}–${options.limits?.storage_gib ?? '—'}）`">
          <el-input v-model.number="form.storage_gib" type="number" step="1" :min="options.minimums?.storage_gib" :max="options.limits?.storage_gib" placeholder="手动输入整数" />
          <el-select v-model="form.storage_gib" placeholder="或选择预设">
            <el-option v-for="n in options.storage_gib" :key="n" :value="n" :label="`${n}Gi`" />
          </el-select>
        </el-form-item>
        <h3 v-if="selectedImage?.ssh_supported" class="form-section-title">连接选项</h3>
        <el-form-item v-if="selectedImage?.ssh_supported" label="启用 SSH 登录">
          <el-switch v-model="form.ssh_enabled" />
          <p>启用后将分配独立的 SSH 内网端口和随机密码，实例运行后可查看连接信息。</p>
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button :disabled="submitting" @click="dialog = false">取消</el-button>
        <el-button type="primary" :disabled="optionsLoading || !images.length || !quotaReady" :loading="submitting" @click="submit">提交</el-button>
      </template>
    </el-dialog>
    <el-dialog v-model="sshDialog" title="SSH 连接" width="min(600px, 95vw)" @close="closeSSH">
      <div v-loading="sshLoading" class="ssh-content">
        <template v-if="sshInfo">
        <p>仅限内网访问，Pod 换节点后主机 IP 可能发生变化。</p>
        <p>主机：{{ sshInfo.host }}　端口：{{ sshInfo.port }}　用户：{{ sshInfo.username }}</p>
        <p>密码：{{ sshVisible ? sshInfo.password : '••••••••' }} <el-button link @click="sshVisible = !sshVisible">{{ sshVisible ? '隐藏' : '显示' }}</el-button><el-button link @click="copySSH(sshInfo.password)">复制</el-button></p>
        <p>{{ sshInfo.command }} <el-button link @click="copySSH(sshInfo.command)">复制命令</el-button></p>
        </template>
        <el-empty v-else-if="!sshLoading" description="连接信息暂不可用，请关闭后重试" />
      </div>
    </el-dialog>
    <el-dialog class="terminal-dialog" :model-value="!!terminalRow" :title="`终端：${terminalRow?.name || ''}`" width="min(1000px, 95vw)" destroy-on-close @close="terminalRow = null">
      <InstanceTerminal v-if="terminalRow" :instance-id="terminalRow.id" />
    </el-dialog>
    <el-drawer :model-value="!!detail" title="实例详情" size="min(600px, 95vw)" @close="detail = null">
      <template v-if="detail">
        <h3>基本信息</h3>
        <dl class="detail-list">
          <div>
            <dt>实例名称</dt>
            <dd>{{ detail.name }}</dd>
          </div>
          <div>
            <dt>镜像快照</dt>
            <dd>{{ detail.image_ref || '暂无' }}</dd>
          </div>
          <div>
            <dt>创建时间（UTC）</dt>
            <dd>{{ detail.created_at || '暂无' }}</dd>
          </div>
          <div>
            <dt>资源规格</dt>
            <dd>{{ detail.cpu_millicores }}m / {{ detail.memory_mib }}Mi / {{ detail.storage_gib }}Gi</dd>
          </div>
        </dl>
        <h3>生命周期</h3>
        <dl class="detail-list">
          <div>
            <dt>创建状态</dt>
            <dd>{{ detail.creation_status || '暂无' }}</dd>
          </div>
          <div>
            <dt>期望状态</dt>
            <dd>{{ detail.desired_state || '暂无' }}</dd>
          </div>
          <div>
            <dt>操作状态</dt>
            <dd>{{ detail.operation_status || '暂无' }}</dd>
          </div>
          <div>
            <dt>失败原因</dt>
            <dd>{{ detail.failure_code || '暂无' }}</dd>
          </div>
          <div>
            <dt>操作错误</dt>
            <dd>{{ detail.operation_error_code || '暂无' }}</dd>
          </div>
        </dl>
        <h3>Kubernetes 运行信息</h3>
        <dl class="detail-list">
          <div>
            <dt>Pod</dt>
            <dd>{{ detail.pod_name || '暂无' }}</dd>
          </div>
          <div>
            <dt>Pod Phase</dt>
            <dd>{{ detail.pod_phase || '暂无' }}</dd>
          </div>
          <div>
            <dt>Ready</dt>
            <dd>{{ detail.pod_ready == null ? '暂无' : detail.pod_ready ? '是' : '否' }}</dd>
          </div>
          <div>
            <dt>Node</dt>
            <dd>{{ detail.node_name || '暂无' }}</dd>
          </div>
          <div>
            <dt>重启次数</dt>
            <dd>{{ detail.restart_count ?? '暂无' }}</dd>
          </div>
          <div>
            <dt>等待原因</dt>
            <dd>{{ detail.container_waiting_reason || '暂无' }}</dd>
          </div>
          <div>
            <dt>终止原因</dt>
            <dd>{{ detail.container_terminated_reason || '暂无' }}</dd>
          </div>
        </dl>
      </template>
    </el-drawer>
    <el-dialog v-model="logDialog" title="最近日志" width="min(900px, 95vw)">
      <p>Pod：{{ logRow?.pod_name || '暂无' }} · 选择读取的最近日志行数。</p>
      <el-select v-model="logLines" style="width: 150px">
        <el-option v-for="n in [...new Set([100, 200, 500, options.log_max_tail_lines ?? 500])].filter(n => n <= (options.log_max_tail_lines ?? 500))" :key="n" :label="`${n} 行`" :value="n" />
      </el-select>
      <el-button :loading="logLoading" @click="loadLogs">刷新日志</el-button>
      <el-alert v-if="logError" :title="logs ? logError + '，当前显示上次读取内容' : logError" type="warning" :closable="false" />
      <pre v-loading="logLoading">{{ logs || (logError ? '日志暂不可用' : '当前暂无日志') }}</pre>
    </el-dialog>
  </main>
</template>
<style scoped>
.ssh-content { min-height:100px; overflow-wrap:anywhere; }
.status-filters { display:flex; align-items:center; gap:6px; flex-wrap:wrap; padding:8px; margin-bottom:16px; background:var(--surface); border:1px solid var(--border); border-radius:12px; }
.status-filters button { border:0; border-radius:8px; padding:9px 17px; color:var(--text-secondary); background:transparent; cursor:pointer; font:inherit; }
.status-filters button.selected { background:var(--primary); color:white; font-weight:600; }
.status-filters span { margin-left:auto; padding:0 10px; color:var(--text-secondary); font-size:12px; }
.form-section-title { margin: 22px 0 14px; padding-top: 18px; border-top: 1px solid var(--border); color: var(--text-primary); font-size: 14px; }
.instance-name {
  min-width: 0;
  overflow-wrap: anywhere;
}
.instance-name strong,.instance-name small {
  display: block;
}
.instance-name small {
  margin-top: 5px;
  color: var(--text-secondary);
}
.detail-list div {
  display: grid;
  grid-template-columns: 130px minmax(0,1fr);
  gap: 12px;
  padding: 10px 0;
  border-bottom: 1px solid var(--border);
}
.detail-list dt {
  color: var(--text-secondary);
}
.detail-list dd {
  margin: 0;
  overflow-wrap: anywhere;
}
.el-alert {
  margin-bottom: 16px;
}
.instance-cards {
  display: none;
}
.el-select {
  width: 100%;
}
pre {
  white-space: pre-wrap;
  max-height: 55vh;
  overflow: auto;
  background: var(--surface-muted);
  padding: 12px;
}
@media(max-width:767px) {
  .instance-table {
    display: none;
  }
  .instance-cards {
    display: grid;
    gap: var(--panel-gap);
  }
  .instance-card {
    padding: var(--panel-padding);
    overflow-wrap: anywhere;
  }
  .instance-card-top {
    display: flex;
    align-items: flex-start;
    justify-content: space-between;
    gap: 10px;
  }
  .instance-card-top strong {
    font-size: 15px;
  }
  .instance-card-top p {
    font-size: 12px;
    color: var(--text-secondary);
    margin: 6px 0 0;
  }
  .instance-spec {
    display: grid;
    grid-template-columns: repeat(3,1fr);
    gap: 8px;
    padding: 18px 0;
    margin: 16px 0;
    border-top: 1px solid var(--border);
    border-bottom: 1px solid var(--border);
  }
  .instance-spec small,.instance-spec b {
    display: block;
  }
  .instance-spec small {
    color: var(--text-secondary);
    font-size: 11px;
    margin-bottom: 6px;
  }
  .instance-spec b {
    font-weight: 600;
    font-size: 13px;
  }
  .instance-card summary {
    font-size: 12px;
    color: var(--text-secondary);
    cursor: pointer;
  }
  .instance-info {
    font-size: 12px;
    color: var(--text-secondary);
    overflow-wrap: anywhere;
  }
  .instance-card-actions {
    margin-top: 18px;
  }
}
</style>
