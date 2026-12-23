<script setup>
import { computed, defineAsyncComponent, onMounted, onUnmounted, reactive, ref, watch } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { useRoute } from 'vue-router'
import { listWorkloads, workloadDetail, workloadEvents, workloadLogs, workloadMetrics, workloadOperation, workloadOperationStatus, deletePlatformPod } from '../../api/workloadMonitor'
import { sampleStorage } from '../../api/platformManagement'
import StorageMonitor from '../../components/StorageMonitor.vue'
import { collectedAt, formatCpu, formatMemory } from '../../utils/monitoring'

const MonitoringChart = defineAsyncComponent(() => import('../../components/MonitoringChart.vue'))
const tabs = [{ value:'all', label:'全部 Pod' }, { value:'abnormal', label:'异常 Pod' }, { value:'cluster', label:'集群组件' }, { value:'platform', label:'平台服务' }, { value:'instances', label:'普通用户实例' }, { value:'other', label:'其他资源' }, {value:'pvc',label:'PVC'}, {value:'pv',label:'PV'}]
const states = [{ value:'all', label:'全部' }, { value:'normal', label:'正常' }, { value:'starting', label:'启动中' }, { value:'abnormal', label:'异常' }, { value:'completed', label:'已完成' }, { value:'terminating', label:'终止中' }, { value:'unknown', label:'未知' }]
const statItems = [
  { key:'total', label:'可见 Pod', tone:'primary', hint:'当前筛选范围' },
  { key:'normal', label:'正常', tone:'success', hint:'运行且就绪' },
  { key:'starting', label:'启动中', tone:'warning', hint:'等待就绪' },
  { key:'abnormal', label:'异常', tone:'danger', hint:'需要重点排查' },
  { key:'completed', label:'已完成', tone:'info', hint:'任务已结束' },
]
const filters = reactive({ namespace:'', node:'', keyword:'', owner:'', instance:'' })
const route = useRoute()
const categoryValues = new Set(tabs.map(item => item.value)), stateValues = new Set(states.map(item => item.value))
function routeFilters() {
  const nextCategory = categoryValues.has(route.query.category) ? route.query.category : 'abnormal'
  let nextState = stateValues.has(route.query.status) ? route.query.status : 'all'
  if (nextCategory === 'abnormal' && !['all', 'abnormal'].includes(nextState)) nextState = 'all'
  return [nextCategory, nextState]
}
const [initialCategory, initialState] = routeFilters()
const category = ref(initialCategory), state = ref(initialState), noPod = ref(false), page = ref(1), pageSize = 10
const rows = ref([]), counts = ref(null), total = ref(null), missing = ref(null), collected = ref(null), metricsAvailable = ref(null)
const loading = ref(false), failed = ref(false), loaded = ref(false)
const snapshotId = ref(null)
const selected = ref(null), detail = ref(null), detailError = ref(false), events = ref(null), eventError = ref(false)
const history = ref(null), historyError = ref(false), range = ref('1h'), logs = ref(null), logError = ref(false)
const detailLoading = ref(false), eventsLoading = ref(false), historyLoading = ref(false), logsLoading = ref(false)
const container = ref(''), tail = ref(100), pending = reactive({})
const podDeletes = reactive({}), podVolumes = ref(null), volumeError = ref(false), volumeStatus = reactive({})
let listController, detailController, eventController, historyController, logController, storageController, refreshTimer, disposed = false, detailVersion = 0
let storageCacheSeconds = 300
const pollers = new Map()
const volumeRetryTimers = new Map(), volumeRetries = new Map()
const lines = computed(() => Object.entries(history.value?.data?.series || {}).map(([key, value]) => ({ ...value, title: key === 'cpu' ? 'CPU' : '内存', color: key === 'cpu' ? '--primary' : '--chart-teal' })))
function age(value) { const time = Date.parse(value); if (!Number.isFinite(time)) return '时间未知'; const minutes = Math.max(0, Math.floor((Date.now() - time) / 60000)); return minutes < 60 ? `${minutes} 分钟` : minutes < 1440 ? `${Math.floor(minutes / 60)} 小时` : `${Math.floor(minutes / 1440)} 天` }
function utilization(used, limit) { if (limit == null || limit <= 0) return '未设置/不可计算'; if (used == null) return '暂无数据'; return `${(used * 100 / limit).toFixed(1)}%` }
function usagePercent(used, limit) { if (used == null || limit == null || limit <= 0) return null; return Math.min(100, Math.max(0, used * 100 / limit)) }
const stateTones = { normal:'success', abnormal:'danger', starting:'warning' }
function stateTone(value) { return stateTones[value] || 'info' }

async function refresh(reuse = false) {
  if (['pvc','pv'].includes(category.value)) return
  listController?.abort()
  const controller = listController = new AbortController()
  loading.value = true
  try {
    const { data } = await listWorkloads({ ...filters, category: category.value, status: state.value, no_pod: noPod.value, page: page.value, page_size: pageSize, snapshot_id: reuse ? snapshotId.value : undefined }, controller.signal)
    if (controller.signal.aborted) return
    rows.value = data.items; counts.value = data.counts; total.value = data.total; missing.value = data.no_pod_count
    collected.value = data.collected_at; snapshotId.value = data.snapshot_id; metricsAvailable.value = data.metrics_available; failed.value = false; loaded.value = true
    if (data.page !== page.value) page.value = data.page
  } catch { if (!controller.signal.aborted) failed.value = true }
  finally { if (!controller.signal.aborted) loading.value = false }
}
function applyFilters() { page.value = 1; refresh() }
function changeCategory(value) { category.value = value; noPod.value = false; if (value === 'abnormal' && !['all','abnormal'].includes(state.value)) state.value = 'all'; if (value !== 'instances') { filters.owner = ''; filters.instance = '' }; page.value = 1; refresh() }
function changeState(value) { state.value = value; if (category.value === 'abnormal' && !['all','abnormal'].includes(value)) category.value = 'all'; page.value = 1; if (value !== 'all') noPod.value = false; refresh() }
function selectSummary(value) { category.value = 'all'; state.value = value; noPod.value = false; page.value = 1; refresh() }
watch(() => [route.query.category, route.query.status], () => {
  const [nextCategory, nextState] = routeFilters()
  if (nextCategory === category.value && nextState === state.value) return
  category.value = nextCategory; state.value = nextState; noPod.value = false; page.value = 1; refresh()
})
function showMissing(value) { noPod.value = value; state.value = 'all'; page.value = 1; refresh() }
function abortDetail() { detailVersion++; detailController?.abort(); eventController?.abort(); historyController?.abort(); logController?.abort(); storageController?.abort(); for (const timer of volumeRetryTimers.values()) clearTimeout(timer); volumeRetryTimers.clear(); volumeRetries.clear() }
function closeDetail() { abortDetail(); selected.value = null; detail.value = events.value = history.value = logs.value = podVolumes.value = null }
async function openDetail(row) {
  abortDetail(); const version = detailVersion; selected.value = row; detail.value = events.value = history.value = logs.value = null
  detailError.value = eventError.value = historyError.value = logError.value = volumeError.value = false; podVolumes.value=null; Object.keys(volumeStatus).forEach(key => delete volumeStatus[key]); range.value = '1h'; tail.value = 100; container.value = ''
  detailController = new AbortController(); detailLoading.value = true
  try {
    const { data } = await workloadDetail(row, detailController.signal)
    if (version !== detailVersion) return
    podVolumes.value = data.volumes || []; volumeError.value = !!data.storage_error; storageCacheSeconds = data.storage_cache_seconds || 300
    detail.value = data; container.value = data.containers?.find(c => c.kind === 'container')?.name || data.containers?.[0]?.name || ''
    storageController = new AbortController(); autoSampleVolumes(version, storageController.signal)
    loadEvents(); loadHistory(); if (container.value) loadLogs()
  } catch { if (version === detailVersion) detailError.value = true }
  finally { if (version === detailVersion) detailLoading.value = false }
}
async function samplePodVolume(row, version = detailVersion, signal = storageController?.signal) {
  if (volumeStatus[row.uid] === 'sampling') return
  volumeStatus[row.uid] = 'sampling'
  try {
    const {data}=await sampleStorage(row, signal)
    if(version!==detailVersion) return
    row.sample_status=data.status; row.usage=data.status==='available' ? data : null
    volumeRetries.delete(row.uid); volumeStatus[row.uid]=data.status==='available' ? 'ready' : 'unavailable'
    if(data.status==='unavailable') armVolumeRetry(row,version,signal,data.retry_after_seconds,true)
  }
  catch (error) {
    if(version===detailVersion && !signal?.aborted) {
      const count=(volumeRetries.get(row.uid) || 0)+1; volumeRetries.set(row.uid,count)
      volumeStatus[row.uid]=count===1 ? 'pending' : 'failed'
      armVolumeRetry(row,version,signal,count===1 ? (error.response?.status===409 ? 31 : 1) : storageCacheSeconds,count!==1)
    }
  }
}
function armVolumeRetry(row,version,signal,seconds,resetAttempts) {
  clearTimeout(volumeRetryTimers.get(row.uid))
  const delay=Math.max(1,Number(seconds) || storageCacheSeconds)*1000+250
  volumeRetryTimers.set(row.uid,setTimeout(()=>{
    volumeRetryTimers.delete(row.uid)
    if(version!==detailVersion || signal?.aborted) return
    if(resetAttempts) volumeRetries.delete(row.uid)
    row.sample_status=null; samplePodVolume(row,version,signal)
  },delay))
}
async function autoSampleVolumes(version, signal) {
  const all = (podVolumes.value || []).filter(volume => volume.bound_verified && !volume.usage)
  for (const volume of all) if(volume.sample_status==='unavailable') armVolumeRetry(volume,version,signal,volume.sample_retry_after_seconds,true)
  const volumes = all.filter(volume => volume.sample_status!=='unavailable')
  for (const volume of volumes) volumeStatus[volume.uid] = 'pending'
  for (const volume of volumes) {
    if (version !== detailVersion || signal.aborted) break
    await samplePodVolume(volume, version, signal)
  }
}
function mountPaths(volume) { return [...new Set((volume.mounts || []).map(mount => `${mount.path}${mount.sub_path ? '（子路径）' : ''}`))].join('、') || '未挂载/未知' }
async function removePod(row) {
  if(podDeletes[row.uid])return
  podDeletes[row.uid]='confirming'
  try { await ElMessageBox.confirm(`Namespace：${row.namespace}\nPod：${row.name}\nUID：${row.uid}\n控制器：${row.controller ? row.controller.kind+' / '+row.controller.name : '未知'}\n异常原因：${row.state_reason || row.state_text}\n仅删除此 Pod，保留控制器、PVC 和 PV；控制器可能创建新 Pod。当前日志和事件可能丢失。`, '删除异常 Pod', {type:'warning',confirmButtonText:'删除 Pod'}) }
  catch { delete podDeletes[row.uid]; return }
  podDeletes[row.uid]='submitting'
  try { const {data}=await deletePlatformPod(row); podDeletes[row.uid]=data.status; ElMessage.success(data.status==='deleted' ? '原 Pod 已删除' : '删除请求已受理'); refresh() }
  catch(error) { podDeletes[row.uid]=!error.response || error.response.status>=500 ? 'unknown' : 'failed'; ElMessage.error(podDeletes[row.uid]==='unknown' ? '删除结果未知，请刷新核对，勿重复提交' : (error.response?.data?.detail || '删除失败')); refresh() }
}
async function clearPodResult(row) {
  if (podDeletes[row.uid] === 'unknown') {
    try { await ElMessageBox.confirm('请先刷新并核对该 Pod 的实际状态，确认后才可再次操作。', '删除结果未知', {type:'warning',confirmButtonText:'我已核对'}) } catch { return }
  }
  delete podDeletes[row.uid]
}
async function loadEvents() {
  if (!selected.value) return
  eventController?.abort(); const controller = eventController = new AbortController(); eventsLoading.value = true
  try { const { data } = await workloadEvents(selected.value, controller.signal); if (!controller.signal.aborted) { events.value = data; eventError.value = false } }
  catch { if (!controller.signal.aborted) eventError.value = true }
  finally { if (!controller.signal.aborted) eventsLoading.value = false }
}
async function loadHistory() {
  if (!selected.value) return
  historyController?.abort(); const controller = historyController = new AbortController(); historyLoading.value = true; history.value = null
  try { const { data } = await workloadMetrics(selected.value, range.value, controller.signal); if (!controller.signal.aborted) { history.value = data; historyError.value = false } }
  catch { if (!controller.signal.aborted) historyError.value = true }
  finally { if (!controller.signal.aborted) historyLoading.value = false }
}
async function loadLogs() {
  if (!selected.value || !container.value) return
  logController?.abort(); const controller = logController = new AbortController(); logsLoading.value = true; logs.value = null
  try { const { data } = await workloadLogs(selected.value, container.value, tail.value, controller.signal); if (!controller.signal.aborted) { logs.value = data; logError.value = false } }
  catch { if (!controller.signal.aborted) logError.value = true }
  finally { if (!controller.signal.aborted) logsLoading.value = false }
}
function enabled(row, action) {
  if (!row.instance_id && !row.id) return false
  if (!row.instance_updated_at || pending[row.instance_id || row.id]) return false
  if (action === 'delete') return row.operation_status === 'idle'
  return row.creation_status === 'created' && row.operation_status === 'idle' && row.desired_state === 'running' && (action !== 'restart' || (!noPod.value && row.ready))
}
function watchOperation(instanceId, operationId) {
  clearTimeout(pollers.get(instanceId))
  let attempts = 0
  async function poll() {
    if (disposed) return
    attempts++
    try {
      const { data } = await workloadOperationStatus(operationId)
      if (disposed) return
      pending[instanceId] = { operationId, status: data.status, message: data.result_summary || data.error_code || '' }
      if (['succeeded', 'failed', 'blocked'].includes(data.status)) { pollers.delete(instanceId); refresh(); return }
    } catch (error) {
      pending[instanceId] = { operationId, status: 'unknown', message: '状态暂不可用，请刷新查看' }
      if ([403, 404].includes(error.response?.status)) { pollers.delete(instanceId); return }
    }
    if (attempts >= 60) { pending[instanceId] = { operationId, status:'unknown', message:'状态仍未确认，请刷新后查看审计' }; pollers.delete(instanceId); return }
    pollers.set(instanceId, setTimeout(poll, 5000))
  }
  poll()
}
async function act(row, action) {
  const id = row.instance_id || row.id, name = row.instance_name || row.name
  if (!enabled(row, action)) return
  pending[id] = { status:'confirming', message:'等待确认' }
  const target = `用户 ${row.owner_name}（ID ${row.owner_id}），实例 ${name}（ID ${id}）`
  const warnings = { stop:'停止工作负载，保留工作目录。', restart:'重启期间实例短暂不可用，保留工作目录。', delete:'将删除 Deployment 和 PVC；工作目录数据可能无法恢复，底层卷保留或销毁取决于存储回收策略。' }
  try {
    if (action === 'delete') await ElMessageBox.prompt(`${target}。${warnings[action]}请输入实例名称确认。`, '永久删除实例', { type:'warning', confirmButtonText:'永久删除', inputValidator: value => value === name || '实例名称不匹配' })
    else await ElMessageBox.confirm(`${target}。${warnings[action]}`, action === 'stop' ? '停止实例' : '重启实例', { type:'warning' })
  } catch { delete pending[id]; return }
  pending[id] = { status:'submitting', message:'正在提交' }
  try {
    const body = { updated_at: row.instance_updated_at, ...(row.uid ? { pod_uid: row.uid } : {}), ...(action === 'delete' ? { confirmation_name:name } : {}) }
    const { data } = await workloadOperation(id, action, body)
    pending[id] = { operationId:data.operation_id, status:'accepted', message:'请求已受理，等待对账结果' }
    watchOperation(id, data.operation_id); refresh()
  } catch (error) {
    const uncertain = !error.response || error.response.status >= 500
    pending[id] = { status: uncertain ? 'unknown' : 'failed', message: uncertain ? '结果未知，请刷新确认，避免重复提交' : (typeof error.response?.data?.detail === 'string' ? error.response.data.detail : '操作未受理') }
    ElMessage[uncertain ? 'warning' : 'error'](pending[id].message); refresh()
  }
}
async function clearResolved(id) {
  const result = pending[id]
  if (!result || ['accepted','executing','submitting','confirming'].includes(result.status)) return
  if (result.status === 'unknown') {
    try { await ElMessageBox.confirm('操作结果仍未确认。请先刷新并核对实例及审计记录，确认后才可再次操作。', '结果未知', { type:'warning', confirmButtonText:'我已核对' }) }
    catch { return }
  }
  clearTimeout(pollers.get(id)); pollers.delete(id); delete pending[id]
}
onMounted(() => { refresh(); refreshTimer = setInterval(refresh, 120000) })
onUnmounted(() => { disposed = true; clearInterval(refreshTimer); listController?.abort(); abortDetail(); for (const timer of pollers.values()) clearTimeout(timer) })
</script>

<template>
  <main>
    <div class="page-heading">
      <div>
        <p class="workload-eyebrow">WORKLOAD / MONITOR</p>
        <h1>工作负载监控</h1>
        <p>查看集群组件、平台服务和普通用户实例。管理员实例不在此页面显示。</p>
      </div>
      <div class="page-actions">
        <span class="live-pill"><i></i>每 2 分钟刷新</span>
        <el-button :loading="loading" @click="refresh()">刷新</el-button>
      </div>
    </div>
    <p class="update-note">最近采集：{{ collectedAt(collected) }} · 指标来源：Metrics Server</p>
    <el-alert v-if="failed" :title="loaded ? '刷新失败，以下为上次获取的数据' : '工作负载数据暂不可用，请重试'" type="error" :closable="false"><el-button text @click="refresh()">重试</el-button></el-alert>
    <el-alert v-if="loaded && !metricsAvailable" title="Metrics Server 暂不可用，基础数据仍可查看" type="warning" :closable="false" />

    <div class="workload-stats">
      <button v-for="item in statItems" :key="item.key" type="button" class="stat-card stat-tile" :class="`tone-${item.tone}`"
        :aria-pressed="category === 'all' && !noPod && state === (item.key === 'total' ? 'all' : item.key)"
        @click="selectSummary(item.key === 'total' ? 'all' : item.key)">
        <span class="tile-label"><i></i>{{ item.label }}</span>
        <strong>{{ counts ? counts[item.key] : '—' }}</strong>
        <small>{{ item.hint }}</small>
      </button>
    </div>
    <p class="update-note">统计基于名称、Namespace、节点和用户筛选，不随标签页或状态选择变化；无 Pod 实例另计。每次刷新重新获取快照。</p>

    <section class="table-surface">
      <div class="table-heading">
        <div><h2>工作负载</h2><p>只读查看 Pod；实例操作以平台实例为目标。</p></div>
        <span v-if="!['pvc','pv'].includes(category)" class="count-pill">{{ total == null ? '数量未知' : `共 ${total} 条` }}</span>
      </div>
      <el-tabs :model-value="category" class="workload-tabs" @update:model-value="changeCategory">
        <el-tab-pane v-for="tab in tabs" :key="tab.value" :label="tab.label" :name="tab.value" />
      </el-tabs>
      <StorageMonitor v-if="['pvc','pv'].includes(category)" :kind="category" />
      <template v-else>
      <div class="filters">
        <el-input v-model.trim="filters.keyword" placeholder="Pod 名称" clearable @keyup.enter="applyFilters"/>
        <el-input v-model.trim="filters.namespace" placeholder="Namespace" clearable @keyup.enter="applyFilters"/>
        <el-input v-model.trim="filters.node" placeholder="节点" clearable @keyup.enter="applyFilters"/>
        <el-input v-if="category === 'instances' || filters.owner || filters.instance" v-model.trim="filters.owner" placeholder="所属用户" clearable @keyup.enter="applyFilters"/>
        <el-input v-if="category === 'instances' || filters.owner || filters.instance" v-model.trim="filters.instance" placeholder="实例名称" clearable @keyup.enter="applyFilters"/>
        <el-select :model-value="state" aria-label="状态" @update:model-value="changeState">
          <el-option v-for="item in states" :key="item.value" :label="item.label" :value="item.value"/>
        </el-select>
        <el-button type="primary" @click="applyFilters">筛选</el-button>
      </div>
      <div v-if="category === 'instances'" class="subviews">
        <el-button :type="!noPod ? 'primary' : 'default'" @click="showMissing(false)">实例 Pod</el-button>
        <el-button :type="noPod ? 'primary' : 'default'" @click="showMissing(true)">无 Pod 的实例（{{ missing ?? '—' }}）</el-button>
      </div>
      <el-table v-loading="loading" :data="rows" :empty-text="failed && !loaded ? '数据暂不可用' : '没有符合条件的数据'" :row-key="row => row.uid || 'instance-' + row.id">
        <el-table-column :label="noPod ? '实例' : 'Pod / 控制器'" min-width="190">
          <template #default="{row}">
            <el-button v-if="!noPod" link type="primary" class="pod-link" @click="openDetail(row)">{{ row.name }}</el-button>
            <strong v-else>{{ row.name }}</strong>
            <small v-if="!noPod">{{ row.controller ? row.controller.kind + ' / ' + row.controller.name : '控制器未知' }}{{ row.ownership_unverified ? ' · 归属待核实' : '' }}</small>
          </template>
        </el-table-column>
        <el-table-column prop="namespace" label="Namespace" min-width="135" />
        <el-table-column v-if="category === 'instances'" label="实例 / 用户" min-width="170">
          <template #default="{row}">{{ row.instance_name || row.name }}<small>{{ row.owner_name }} · ID {{ row.owner_id }}</small></template>
        </el-table-column>
        <el-table-column v-if="!noPod" label="状态 / Ready" min-width="155">
          <template #default="{row}">
            <el-tag :type="stateTone(row.state)" effect="light" round size="small">{{ row.state_text }}</el-tag>
            <small>{{ row.ready_count == null ? 'Ready 未知' : `Ready ${row.ready_count}/${row.container_count}` }} · {{ row.state_reason || row.phase }}</small>
          </template>
        </el-table-column>
        <el-table-column v-if="!noPod" label="节点 / 重启" min-width="150">
          <template #default="{row}">{{ row.node_name || '未调度' }}<small>重启 {{ row.restart_count ?? '未知' }} 次{{ row.state === 'normal' && row.restart_count > 0 ? ' · 需关注' : '' }}</small></template>
        </el-table-column>
        <el-table-column v-if="!noPod" label="CPU / 内存" min-width="150">
          <template #default="{row}"><span class="metric-strong">{{ formatCpu(row.cpu_usage_millicores) }}</span><small>{{ formatMemory(row.memory_usage_bytes) }}</small></template>
        </el-table-column>
        <el-table-column v-if="!noPod" label="创建至今" min-width="150">
          <template #default="{row}">{{ age(row.created_at) }}<small>{{ collectedAt(row.created_at) }}</small></template>
        </el-table-column>
        <el-table-column label="操作" min-width="250">
          <template #default="{row}">
            <div class="table-actions">
              <el-button v-if="!noPod" link type="primary" @click="openDetail(row)">详情</el-button>
              <el-button v-if="row.category==='platform' && row.state==='abnormal'" link type="danger" :disabled="!!podDeletes[row.uid]" @click="removePod(row)">删除 Pod</el-button>
              <template v-if="category === 'instances'">
                <el-button v-for="action in ['stop','restart','delete']" :key="action" link :type="action === 'delete' ? 'danger' : 'primary'" :disabled="!enabled(row, action)" @click="act(row, action)">{{ {stop:'停止实例',restart:'重启实例',delete:'删除实例'}[action] }}</el-button>
              </template>
            </div>
            <small v-if="category === 'instances' && pending[row.instance_id || row.id]">{{ pending[row.instance_id || row.id].status }} · {{ pending[row.instance_id || row.id].message }} <el-button link @click="clearResolved(row.instance_id || row.id)">清除提示</el-button></small>
            <small v-if="podDeletes[row.uid]">{{ {confirming:'等待确认',submitting:'正在提交',accepted:'已受理',deleted:'已删除',failed:'删除失败，请刷新',unknown:'结果未知，请刷新核对'}[podDeletes[row.uid]] }} <el-button v-if="['failed','unknown'].includes(podDeletes[row.uid])" link @click="clearPodResult(row)">清除提示</el-button></small>
          </template>
        </el-table-column>
      </el-table>
      <div class="table-pagination">
        <el-pagination v-model:current-page="page" :page-size="pageSize" :total="total || 0" layout="total, prev, pager, next" @current-change="() => refresh(true)" />
      </div>
      </template>
    </section>

    <el-drawer :model-value="!!selected" size="min(940px, 96vw)" append-to-body destroy-on-close class="workload-drawer" @close="closeDetail">
      <template #header>
        <div class="drawer-heading">
          <span class="drawer-eyebrow">POD DETAIL</span>
          <strong>{{ selected?.name || 'Pod 详情' }}</strong>
          <span v-if="detail" class="drawer-sub">{{ detail.namespace }} · {{ detail.node_name || '未调度' }}</span>
        </div>
      </template>
      <el-skeleton v-if="detailLoading" :rows="6" animated />
      <el-empty v-else-if="detailError" description="Pod 详情暂不可用或已变化">
        <el-button type="primary" @click="openDetail(selected)">重试</el-button>
      </el-empty>
      <div v-else-if="detail" class="detail-body">
        <section class="detail-hero">
          <div class="hero-top">
            <el-tag :type="stateTone(detail.state)" effect="dark" round>{{ detail.state_text }}</el-tag>
            <span class="hero-reason">{{ detail.state_reason || detail.phase }}</span>
          </div>
          <h3>{{ detail.name }}</h3>
          <div class="hero-meta">
            <div><em>Namespace</em><span>{{ detail.namespace }}</span></div>
            <div><em>节点</em><span>{{ detail.node_name || '未调度' }}</span></div>
            <div><em>Pod IP</em><span>{{ detail.pod_ip || '暂无' }}</span></div>
            <div><em>创建时间</em><span>{{ collectedAt(detail.created_at) }}</span></div>
            <div><em>控制器</em><span>{{ detail.controller ? detail.controller.kind + ' / ' + detail.controller.name : '控制器未知' }}</span></div>
            <div><em>Ready / 重启</em><span>{{ detail.ready_count == null ? '未知' : `${detail.ready_count}/${detail.container_count}` }} · 重启 {{ detail.restart_count ?? '未知' }} 次</span></div>
          </div>
          <div class="hero-foot">
            <span class="mono">UID {{ detail.uid }}</span>
            <span v-if="detail.instance_id">实例 {{ detail.instance_name }} · 用户 {{ detail.owner_name }}（ID {{ detail.owner_id }}）</span>
            <span v-if="detail.ownership_unverified" class="hero-warn">归属待核实，仅可查看</span>
          </div>
        </section>

        <section class="detail-section">
          <div class="section-head">
            <div>
              <h3>资源概览</h3>
              <p class="hint">当前用量：Metrics Server · {{ collectedAt(detail.metrics_collected_at) }}；申请与限制：Kubernetes。{{ detail.requests_estimated ? '部分资源申请为估算值。' : '' }}</p>
            </div>
          </div>
          <div class="resource-grid">
            <article class="resource-card res-cpu">
              <div class="res-head">
                <span class="res-badge">CPU</span>
                <strong>{{ formatCpu(detail.cpu_usage_millicores) }}</strong>
              </div>
              <div class="res-bar"><i :style="{ width: `${usagePercent(detail.cpu_usage_millicores, detail.cpu_limits_millicores) ?? 0}%` }"></i></div>
              <dl class="res-facts">
                <div><dt>申请</dt><dd>{{ detail.cpu_requests_millicores == null ? '未设置/未知' : formatCpu(detail.cpu_requests_millicores) }}</dd></div>
                <div><dt>限制</dt><dd>{{ detail.cpu_limits_millicores == null ? '未设置/未知' : formatCpu(detail.cpu_limits_millicores) }}</dd></div>
                <div><dt>使用率</dt><dd>{{ utilization(detail.cpu_usage_millicores, detail.cpu_limits_millicores) }}</dd></div>
              </dl>
            </article>
            <article class="resource-card res-mem">
              <div class="res-head">
                <span class="res-badge">内存</span>
                <strong>{{ formatMemory(detail.memory_usage_bytes) }}</strong>
              </div>
              <div class="res-bar"><i :style="{ width: `${usagePercent(detail.memory_usage_bytes, detail.memory_limits_bytes) ?? 0}%` }"></i></div>
              <dl class="res-facts">
                <div><dt>申请</dt><dd>{{ detail.memory_requests_bytes == null ? '未设置/未知' : formatMemory(detail.memory_requests_bytes) }}</dd></div>
                <div><dt>限制</dt><dd>{{ detail.memory_limits_bytes == null ? '未设置/未知' : formatMemory(detail.memory_limits_bytes) }}</dd></div>
                <div><dt>使用率</dt><dd>{{ utilization(detail.memory_usage_bytes, detail.memory_limits_bytes) }}</dd></div>
              </dl>
            </article>
            <article v-for="volume in (podVolumes || []).filter(v=>v.bound_verified)" :key="volume.uid" class="resource-card">
              <div class="res-head"><span class="res-badge">存储 · {{ volume.name }}</span><strong>{{ volume.usage ? formatMemory(volume.usage.used_bytes) : '暂无数据' }}</strong></div>
              <div v-if="volume.usage && volume.request_bytes > 0" class="res-bar" :title="`${volume.usage.source} / PVC 申请容量`"><i :style="{width:`${usagePercent(volume.usage.used_bytes,volume.request_bytes)}%`}"></i></div>
              <div v-else class="res-bar res-bar-unknown" aria-label="用量暂不可用"></div>
              <dl class="res-facts">
                <div><dt>申请</dt><dd>{{ volume.request_bytes == null ? '未知' : formatMemory(volume.request_bytes) }}</dd></div>
                <div><dt>挂载点</dt><dd>{{ mountPaths(volume) }}</dd></div>
                <div><dt>使用率</dt><dd>{{ volume.usage ? utilization(volume.usage.used_bytes,volume.request_bytes) : '暂无数据' }}</dd></div>
              </dl>
              <p v-if="!volume.usage && ['pending','sampling'].includes(volumeStatus[volume.uid])" class="hint">正在采集用量…</p>
            </article>
          </div>
          <p v-if="volumeError" class="hint">PVC 信息暂不可用。</p><p v-if="podVolumes?.some(v=>!v.bound_verified)" class="hint">部分 PVC 尚未可靠绑定，可在 PVC 标签查看。</p>
        </section>

        <section class="detail-section">
          <div class="section-head">
            <div><h3>容器</h3><p class="hint">按容器查看状态、重启次数与资源申请。</p></div>
          </div>
          <div class="detail-table">
            <el-table :data="detail.containers" empty-text="暂无容器数据">
              <el-table-column prop="name" label="容器" min-width="130"/>
              <el-table-column label="类型" width="80"><template #default="{row}">{{ row.kind === 'init' ? '初始化' : '普通' }}</template></el-table-column>
              <el-table-column label="状态 / 原因" min-width="130"><template #default="{row}">{{ row.state }} · {{ row.reason || '—' }}</template></el-table-column>
              <el-table-column label="Ready / 重启" min-width="125"><template #default="{row}">{{ row.ready == null ? '未知' : row.ready ? '是' : '否' }} / {{ row.restarts ?? '未知' }}</template></el-table-column>
              <el-table-column prop="last_reason" label="上次终止" min-width="120"/>
              <el-table-column label="当前 CPU / 内存" min-width="150"><template #default="{row}">{{ formatCpu(row.cpu_usage_millicores) }} / {{ formatMemory(row.memory_usage_bytes) }}</template></el-table-column>
              <el-table-column label="申请 / 限制" min-width="200"><template #default="{row}">CPU {{ row.cpu_requests_millicores ?? '未设置' }} / {{ row.cpu_limits_millicores ?? '未设置' }} m<br>内存 {{ row.memory_requests_bytes == null ? '未设置' : formatMemory(row.memory_requests_bytes) }} / {{ row.memory_limits_bytes == null ? '未设置' : formatMemory(row.memory_limits_bytes) }}</template></el-table-column>
            </el-table>
          </div>
        </section>

        <section class="detail-section">
          <div class="section-head">
            <div><h3>资源趋势</h3><p class="hint">Prometheus · 当前 Pod 名称；重建后的历史受监控保留及标签限制。</p></div>
            <el-select v-model="range" aria-label="趋势时间范围" @change="loadHistory">
              <el-option label="1 小时" value="1h"/><el-option label="6 小时" value="6h"/><el-option label="24 小时" value="24h"/>
            </el-select>
          </div>
          <el-alert v-if="historyError || history?.status === 'unavailable'" title="历史指标暂不可用" type="warning" :closable="false"><el-button text @click="loadHistory">重试</el-button></el-alert>
          <el-skeleton v-else-if="historyLoading" :rows="3" animated/>
          <p v-else-if="!history?.point_count" class="hint">暂无历史数据</p>
          <template v-else>
            <el-alert v-if="history.status === 'partial'" :title="history.warnings?.join('；') || '部分历史指标不可用'" type="warning" :closable="false"/>
            <p class="hint">查询截至 {{ collectedAt(history.collected_at) }}</p>
            <div class="charts">
              <div v-for="line in lines" :key="line.title" class="chart-card">
                <div class="chart-head">
                  <span class="chart-dot" :class="line.title === 'CPU' ? 'cpu' : 'mem'"></span>
                  <strong>{{ line.title }}</strong>
                  <em>{{ line.unit }}</em>
                </div>
                <MonitoringChart v-if="line.values?.some(Number.isFinite)" :times="history.data.timestamps" :lines="[line]" :unit="line.unit" />
                <p v-else class="hint">{{ line.status === 'unavailable' ? '指标不可用' : '暂无历史数据' }}</p>
              </div>
            </div>
          </template>
        </section>

        <section class="detail-section">
          <div class="section-head">
            <div><h3>最近事件</h3><p class="hint">Pod 相关事件与告警记录。</p></div>
            <el-button :loading="eventsLoading" text @click="loadEvents">刷新</el-button>
          </div>
          <el-alert v-if="eventError" title="事件暂不可用" type="warning" :closable="false"/>
          <div v-else class="detail-table">
            <el-table :data="events?.data || []" empty-text="暂无事件；不代表故障不存在">
              <el-table-column label="时间" min-width="170"><template #default="{row}">{{ collectedAt(row.time) }}</template></el-table-column>
              <el-table-column prop="type" label="类型" width="90"/>
              <el-table-column prop="reason" label="原因" min-width="120"/>
              <el-table-column prop="count" label="次数" width="75"/>
              <el-table-column prop="message" label="信息" min-width="220"/>
            </el-table>
          </div>
        </section>

        <section class="detail-section">
          <div class="section-head">
            <div><h3>容器日志</h3></div>
            <div class="log-controls">
              <el-select v-model="container" aria-label="容器" @change="loadLogs">
                <el-option v-for="item in detail.containers" :key="item.name" :label="item.name + (item.kind === 'init' ? '（初始化）' : '')" :value="item.name"/>
              </el-select>
              <el-select v-model="tail" aria-label="日志行数" @change="loadLogs">
                <el-option v-for="n in [100,200,500]" :key="n" :label="`${n} 行`" :value="n"/>
              </el-select>
              <el-button :loading="logsLoading" @click="loadLogs">刷新</el-button>
            </div>
          </div>
          <el-alert v-if="logError" title="日志暂不可用，请重试或确认容器仍存在" type="warning" :closable="false"/>
          <div v-else-if="logs" class="log-shell">
            <div class="log-bar">
              <span class="log-dots" aria-hidden="true"><i></i><i></i><i></i></span>
              <span>已脱敏 · {{ collectedAt(logs.collected_at) }}{{ logs.data?.truncated ? ' · 内容已截断' : '' }}</span>
            </div>
            <pre>{{ logs.data?.logs || '暂无日志' }}</pre>
          </div>
        </section>
      </div>
    </el-drawer>
  </main>
</template>

<style scoped>
.workload-eyebrow {
  margin: 0 0 10px !important;
  color: var(--primary) !important;
  font-family: var(--font-mono);
  font-size: 10.5px !important;
  font-weight: 600;
  letter-spacing: .14em;
  display: inline-flex;
  align-items: center;
  gap: 8px;
}
.workload-eyebrow::before {
  content: '';
  width: 18px;
  height: 2px;
  border-radius: 2px;
  background: linear-gradient(90deg, var(--primary), var(--accent));
}
.live-pill {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  height: 36px;
  padding: 0 13px;
  border-radius: 999px;
  border: 1px solid var(--border);
  background: var(--surface);
  color: var(--text-secondary);
  font-size: 12px;
  font-weight: 600;
  white-space: nowrap;
}
.live-pill i { width: 7px; height: 7px; border-radius: 50%; background: var(--accent); box-shadow: 0 0 0 3px var(--accent-soft); }
.update-note, .hint { color: var(--text-secondary); font-size: 12px; line-height: 1.65; }
.update-note { margin: 0 0 6px; }

.workload-stats { display: grid; grid-template-columns: repeat(5, minmax(0, 1fr)); gap: 12px; margin: 16px 0 10px; }
.stat-tile {
  text-align: left;
  cursor: pointer;
  font: inherit;
  padding: 18px;
  --tone: var(--primary);
  --tone-soft: var(--primary-soft);
  transition: transform .18s ease, box-shadow .18s ease, border-color .18s ease;
}
.stat-tile:hover { transform: translateY(-2px); box-shadow: var(--panel-shadow-hover); }
.stat-tile:focus-visible { outline: none; box-shadow: 0 0 0 3px var(--tone-soft), var(--panel-shadow-hover); }
.stat-tile.tone-success { --tone: var(--success); --tone-soft: var(--success-soft); }
.stat-tile.tone-warning { --tone: var(--warning); --tone-soft: var(--warning-soft); }
.stat-tile.tone-danger { --tone: var(--danger); --tone-soft: var(--danger-soft); }
.stat-tile.tone-info { --tone: var(--info); --tone-soft: var(--info-soft); }
.stat-tile::after { background: linear-gradient(90deg, var(--tone), transparent); }
.stat-tile .tile-label { display: flex; align-items: center; gap: 8px; color: var(--text-secondary); font-size: 12.5px; }
.tile-label i { width: 8px; height: 8px; border-radius: 50%; background: var(--tone); box-shadow: 0 0 0 3px var(--tone-soft); }
.stat-tile strong { margin: 12px 0 4px; font-size: clamp(24px, 2vw, 30px); }
.stat-tile small { color: var(--text-secondary); font-size: 11.5px; }
.stat-tile[aria-pressed="true"] { border-color: var(--tone); box-shadow: 0 0 0 3px var(--tone-soft), var(--panel-shadow); }
.stat-tile[aria-pressed="true"] strong { color: var(--tone); }

.table-surface { margin-top: 8px; }
.count-pill {
  display: inline-flex;
  align-items: center;
  height: 26px;
  padding: 0 11px;
  border-radius: 999px;
  background: var(--primary-soft);
  color: var(--primary);
  font-size: 12px;
  font-weight: 600;
  font-family: var(--font-mono);
}
.workload-tabs { padding: 0 20px; }
.workload-tabs :deep(.el-tabs__header) { margin: 0; }
.workload-tabs :deep(.el-tabs__nav-wrap) { overflow-x: auto; }
.workload-tabs :deep(.el-tabs__nav-wrap::after) { display: none; }
.workload-tabs :deep(.el-tabs__nav) { display: flex; gap: 4px; padding: 4px; background: var(--surface-muted); border-radius: 12px; }
.workload-tabs :deep(.el-tabs__item) {
  height: 34px;
  line-height: 34px;
  padding: 0 14px !important;
  border-radius: 9px;
  font-size: 13px;
  color: var(--text-secondary);
  transition: background-color .16s ease, color .16s ease, box-shadow .16s ease;
}
.workload-tabs :deep(.el-tabs__item:hover) { color: var(--primary); }
.workload-tabs :deep(.el-tabs__item.is-active) { background: var(--surface); color: var(--primary); box-shadow: 0 2px 8px rgb(21 27 53 / 10%); }
.workload-tabs :deep(.el-tabs__active-bar) { display: none; }

.filters {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 10px;
  margin: 14px 20px 16px;
  padding: 12px;
  border: 1px solid var(--border);
  border-radius: 14px;
  background: var(--surface-muted);
}
.filters .el-input, .filters .el-select { width: 160px; flex: 0 1 160px; }
.filters .el-button { margin-left: auto; }
.subviews { display: flex; flex-wrap: wrap; gap: 8px; padding: 0 20px 14px; }

small { display: block; margin-top: 4px; color: var(--text-secondary); font-size: 12px; overflow-wrap: anywhere; }
.pod-link { font-family: var(--font-mono); font-weight: 600; font-size: 13px; letter-spacing: -.01em; }
.metric-strong { font-variant-numeric: tabular-nums; font-weight: 600; }

/* ---------- Detail drawer ---------- */
.drawer-heading { display: flex; flex-direction: column; gap: 4px; min-width: 0; }
.drawer-eyebrow { font-family: var(--font-mono); font-size: 10px; font-weight: 600; letter-spacing: .16em; color: var(--primary); }
.drawer-heading strong { font-family: var(--font-display); font-size: 19px; font-weight: 700; letter-spacing: -.02em; color: var(--text-primary); overflow-wrap: anywhere; }
.drawer-sub { color: var(--text-secondary); font-size: 12px; }
.detail-body { display: flex; flex-direction: column; gap: 20px; }

.detail-hero {
  position: relative;
  overflow: hidden;
  padding: 20px;
  border: 1px solid var(--border);
  border-radius: 16px;
  background: linear-gradient(135deg, #f6f4ff 0%, #f1fbf8 62%, #ffffff 100%);
  box-shadow: var(--panel-shadow);
}
.detail-hero::before { content: ''; position: absolute; inset: 0 0 auto; height: 3px; background: linear-gradient(90deg, var(--primary), var(--accent)); }
.hero-top { display: flex; align-items: center; flex-wrap: wrap; gap: 10px; }
.hero-reason { color: var(--text-secondary); font-size: 12.5px; }
.detail-hero h3 { margin: 12px 0 14px; font-family: var(--font-display); font-size: 22px; font-weight: 700; letter-spacing: -.02em; color: var(--text-primary); overflow-wrap: anywhere; }
.hero-meta { display: grid; grid-template-columns: repeat(auto-fit, minmax(160px, 1fr)); gap: 12px 18px; }
.hero-meta em { display: block; font-style: normal; margin-bottom: 3px; font-family: var(--font-mono); font-size: 10.5px; letter-spacing: .1em; text-transform: uppercase; color: var(--text-secondary); }
.hero-meta span { font-size: 13px; color: var(--text-primary); overflow-wrap: anywhere; }
.hero-foot { display: flex; flex-wrap: wrap; gap: 8px 16px; margin-top: 16px; padding-top: 12px; border-top: 1px dashed var(--border-strong); color: var(--text-secondary); font-size: 12px; }
.hero-foot .mono { font-family: var(--font-mono); font-size: 11.5px; overflow-wrap: anywhere; }
.hero-warn { color: var(--danger); font-weight: 600; }

.detail-section { display: flex; flex-direction: column; gap: 12px; }
.section-head { display: flex; align-items: flex-end; justify-content: space-between; flex-wrap: wrap; gap: 12px; }
.section-head h3 { margin: 0; font-family: var(--font-display); font-size: 16px; font-weight: 700; letter-spacing: -.015em; color: var(--text-primary); }
.section-head .el-select { width: 132px; }
.hint { margin: 6px 0 0; }

.resource-grid { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 12px; }
.resource-card { padding: 16px; border: 1px solid var(--border); border-radius: 14px; background: var(--surface); box-shadow: 0 1px 2px rgb(21 27 53 / 4%); --res-tone: var(--primary); --res-soft: var(--primary-soft); }
.res-mem { --res-tone: var(--accent-strong); --res-soft: var(--accent-soft); }
.res-head { display: flex; align-items: center; justify-content: space-between; gap: 10px; }
.res-badge { display: inline-flex; align-items: center; padding: 3px 9px; border-radius: 999px; font-family: var(--font-mono); font-size: 11px; font-weight: 700; letter-spacing: .06em; color: var(--res-tone); background: var(--res-soft); }
.res-head strong { font-family: var(--font-display); font-size: 20px; font-weight: 700; letter-spacing: -.02em; color: var(--text-primary); font-variant-numeric: tabular-nums; }
.res-bar { margin: 12px 0 14px; height: 7px; border-radius: 999px; background: var(--track); overflow: hidden; }
.res-bar-unknown { background: transparent; }
.res-bar i { display: block; height: 100%; border-radius: 999px; background: linear-gradient(90deg, var(--res-tone), var(--accent)); transition: width .3s ease; }
.res-facts { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 10px; margin: 0; }
.res-facts dt { margin-bottom: 3px; font-size: 11px; color: var(--text-secondary); }
.res-facts dd { margin: 0; font-size: 13px; font-weight: 600; color: var(--text-primary); font-variant-numeric: tabular-nums; overflow-wrap: anywhere; }

.detail-table { border: 1px solid var(--border); border-radius: 14px; overflow: hidden; background: var(--surface); }

.charts { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 12px; }
.chart-card { padding: 14px; border: 1px solid var(--border); border-radius: 14px; background: var(--surface); }
.chart-head { display: flex; align-items: center; gap: 8px; margin-bottom: 6px; }
.chart-head strong { font-size: 13px; color: var(--text-primary); }
.chart-head em { font-style: normal; margin-left: auto; font-family: var(--font-mono); font-size: 11.5px; color: var(--text-secondary); }
.chart-dot { width: 8px; height: 8px; border-radius: 50%; }
.chart-dot.cpu { background: var(--primary); }
.chart-dot.mem { background: var(--chart-teal); }

.log-controls { display: flex; align-items: center; flex-wrap: wrap; gap: 8px; }
.log-controls .el-select { width: 118px; }
.log-controls .el-select:first-child { width: 170px; }
.log-shell { border: 1px solid #1b2742; border-radius: 14px; overflow: hidden; background: #101828; box-shadow: 0 12px 30px -18px rgb(16 24 40 / 60%); }
.log-bar { display: flex; align-items: center; gap: 10px; padding: 9px 14px; background: #162136; border-bottom: 1px solid #1e2a45; color: #93a4c3; font-family: var(--font-mono); font-size: 11.5px; }
.log-dots { display: inline-flex; gap: 5px; }
.log-dots i { width: 8px; height: 8px; border-radius: 50%; background: #3a4a6b; }
.log-dots i:first-child { background: #e0697a; }
.log-dots i:nth-child(2) { background: #e3a64a; }
.log-dots i:nth-child(3) { background: #3fbf9b; }
.log-shell pre { margin: 0; padding: 14px; max-height: 340px; overflow: auto; white-space: pre-wrap; overflow-wrap: anywhere; background: transparent; color: #dbe6f5; font-family: var(--font-mono); font-size: 12px; line-height: 1.65; }

@media (max-width: 900px) {
  .workload-stats { grid-template-columns: repeat(2, minmax(0, 1fr)); }
}
@media (max-width: 767px) {
  .workload-stats { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  .filters { margin: 12px 14px 14px; }
  .filters .el-input, .filters .el-select { width: 100%; flex: 1 1 100%; }
  .filters .el-button { margin-left: 0; width: 100%; }
  .resource-grid, .charts { grid-template-columns: 1fr; }
  .res-facts, .hero-meta { grid-template-columns: 1fr 1fr; }
  .log-controls { width: 100%; }
  .log-controls .el-select, .log-controls .el-select:first-child { flex: 1 1 140px; width: auto; }
}
</style>
