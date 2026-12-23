<script setup>
import { onMounted, onUnmounted, reactive, ref, watch } from 'vue'
import { ElMessage } from 'element-plus'
import { listStorage, storageDetail, sampleStorage } from '../api/platformManagement'
import { collectedAt, formatMemory } from '../utils/monitoring'
import { createStorageSamplingQueue, storageSampleKey, storageSampleTarget } from '../utils/storage-sampling'
const props=defineProps({kind:{type:String,required:true}})
const filters=reactive({keyword:'',namespace:'',status:'',storage_class:''})
const rows=ref([]), total=ref(0), page=ref(1), loading=ref(false), failure=ref(''), collected=ref(null), selected=ref(null), sampleStatus=reactive({})
let controller, refreshTimer, disposed=false, detailVersion=0, cacheSeconds=300
const retryTimers = new Map(), retries = new Map()
function targetFor(row) { return row && storageSampleTarget(props.kind,row) }
function keyFor(row) { const target=targetFor(row); return target ? storageSampleKey(target) : null }
function currentRows() { return [...rows.value, ...(selected.value ? [selected.value] : [])] }
function applySample(key, data) {
  for (const row of currentRows()) {
    if (keyFor(row)!==key) continue
    row.sample_status=data.status
    row.sample_retry_after_seconds=data.retry_after_seconds || null
    if (props.kind==='pvc') row.usage=data.status==='available' ? data : null
    else { row.claim_usage_source=data.source || null; row.usage=data.status==='available' && data.source==='卷指标' ? data : null }
  }
}
function armRetry(key,target,seconds,resetAttempts=true) {
  if (retryTimers.has(key)) return
  const delay=Math.max(1,Number(seconds) || cacheSeconds)*1000+250
  retryTimers.set(key,setTimeout(()=>{
    retryTimers.delete(key)
    if (disposed || !currentRows().some(row=>keyFor(row)===key && !row.usage && !row.claim_usage_source)) return
    for (const row of currentRows()) if (keyFor(row)===key) row.sample_status=null
    if (resetAttempts) retries.delete(key)
    delete sampleStatus[key]; schedule(target)
  },delay))
}
const queue = createStorageSamplingQueue({
  sample: async (target, signal) => (await sampleStorage(target,signal)).data,
  onStart: key => { sampleStatus[key]={state:'sampling'} },
  onSuccess: (key,data,target) => {
    clearTimeout(retryTimers.get(key)); retryTimers.delete(key); retries.delete(key)
    sampleStatus[key]={state:data.status==='available' ? 'ready' : 'unavailable'}; applySample(key,data)
    if (data.status==='unavailable') armRetry(key,target,data.retry_after_seconds)
  },
  onFailure: (key,error,target) => {
    const count=(retries.get(key) || 0)+1; retries.set(key,count)
    sampleStatus[key]={state:count===1 ? 'pending' : 'failed'}
    armRetry(key,target,count===1 ? (error.response?.status===409 ? 31 : 1) : cacheSeconds,count!==1)
  },
})
function schedule(target) {
  const key=storageSampleKey(target)
  if (queue.enqueue(key,target) && sampleStatus[key]?.state!=='sampling') sampleStatus[key]={state:'pending'}
}
function scheduleVisible() {
  const keys=new Set()
  for (const row of currentRows()) {
    const target=targetFor(row)
    if (!target) continue
    const key=storageSampleKey(target); keys.add(key)
    if (row.sample_status==='unavailable') armRetry(key,target,row.sample_retry_after_seconds)
    else if (!row.usage && !(props.kind==='pv' && row.claim_usage_source) && !retryTimers.has(key)) schedule(target)
  }
  queue.retain(keys)
  for (const key of Object.keys(sampleStatus)) if (!keys.has(key) && sampleStatus[key].state==='pending') delete sampleStatus[key]
}
function statusFor(row) { return sampleStatus[keyFor(row)] }
async function load() {
  controller?.abort(); const current=controller=new AbortController(); loading.value=true
  try { const {data}=await listStorage(props.kind,{...filters,page:page.value,page_size:10},current.signal); if(current.signal.aborted)return; rows.value=data.items;total.value=data.total;collected.value=data.collected_at;cacheSeconds=data.cache_seconds || 300;failure.value=''; scheduleVisible() }
  catch { if(!current.signal.aborted) failure.value='存储信息暂不可用，请重试' }
  finally { if(!current.signal.aborted) loading.value=false }
}
function search(){page.value=1;load()}
async function open(row){
  const version=++detailVersion, kind=props.kind
  try {
    const {data}=await storageDetail(kind,row)
    if (disposed || version!==detailVersion || kind!==props.kind) return
    const current=rows.value.find(item=>item.uid===data.uid)
    if (current?.usage) data.usage=current.usage
    if (current?.claim_usage_source) data.claim_usage_source=current.claim_usage_source
    if (current?.sample_status==='unavailable') { data.sample_status=current.sample_status; data.sample_retry_after_seconds=current.sample_retry_after_seconds }
    selected.value=data; scheduleVisible()
  } catch { if (!disposed && version===detailVersion) ElMessage.error('存储详情暂不可用') }
}
function close(){detailVersion++;selected.value=null;scheduleVisible()}
watch(()=>props.kind,()=>{detailVersion++;page.value=1;selected.value=null;if(props.kind==='pv') filters.namespace='';load()})
onMounted(()=>{load();refreshTimer=setInterval(load,120000)})
onUnmounted(()=>{disposed=true;detailVersion++;controller?.abort();clearInterval(refreshTimer);for(const timer of retryTimers.values())clearTimeout(timer);queue.dispose()})

/* ---------- Presentation helpers for the detail drawer ---------- */
const phaseTone = phase => ({ Bound:'success', Active:'success', Available:'success', Pending:'warning', Released:'info', Failed:'danger', Lost:'danger' }[phase] || 'info')
const eventTone = reason => /fail|error|backoff|unhealthy|conflict/i.test(reason || '') ? 'danger'
  : /provision|resiz|schedul|bind|attach|mount/i.test(reason || '') ? 'success' : 'info'
const pendingState = row => ['pending','sampling'].includes(statusFor(row)?.state)
const capacityOf = row => props.kind==='pvc' ? row?.request_bytes : row?.capacity_bytes
const usageBase = row => row?.usage?.capacity_bytes || capacityOf(row)
const usagePercentOf = row => { const base=usageBase(row); return row?.usage && base>0 ? Math.min(100,row.usage.used_bytes*100/base) : null }
const usageRate = row => { const pct=usagePercentOf(row); return pct==null ? '暂无数据' : `${pct.toFixed(1)}%` }
const usageSource = row => row?.usage?.source || (estimateOnly(row) ? '挂载目录估算' : '暂无有效采样')
const estimateOnly = row => row?.usage?.source==='挂载目录估算' || (props.kind==='pv' && row?.claim_usage_source==='挂载目录估算')
const formatAffinity = value => { try { return JSON.stringify(value,null,2) } catch { return String(value) } }
const headerSub = row => [props.kind==='pvc' ? row.namespace : (row.storage_class || '未设置 StorageClass'), row.phase || '未知状态'].filter(Boolean).join(' · ')
</script>
<template>
  <div>
    <div class="storage-filters"><el-input v-model.trim="filters.keyword" placeholder="名称" clearable @keyup.enter="search"/><el-input v-if="kind==='pvc'" v-model.trim="filters.namespace" placeholder="Namespace" clearable @keyup.enter="search"/><el-input v-model.trim="filters.status" placeholder="状态" clearable @keyup.enter="search"/><el-input v-model.trim="filters.storage_class" placeholder="StorageClass" clearable @keyup.enter="search"/><el-button type="primary" @click="search">筛选</el-button><el-button :loading="loading" @click="load">刷新</el-button></div>
    <p class="hint">采集时间 {{ collectedAt(collected) }}。用量显示最近采样；目录估算不等同于底层卷已用量。</p>
    <el-alert v-if="failure" :title="failure" type="error" :closable="false" />
    <el-table v-loading="loading" :data="rows" empty-text="没有符合条件的存储资源">
      <el-table-column label="名称" min-width="180"><template #default="{row}"><span class="name-strong">{{ row.name }}</span></template></el-table-column>
      <el-table-column v-if="kind==='pvc'" prop="namespace" label="Namespace" min-width="130"/>
      <el-table-column label="状态" min-width="100"><template #default="{row}"><el-tag :type="phaseTone(row.phase)" effect="light" round size="small">{{ row.phase || '未知' }}</el-tag></template></el-table-column>
      <el-table-column :label="kind==='pvc'?'申请 / 绑定容量':'声明容量'" min-width="150"><template #default="{row}">{{ formatMemory(kind==='pvc'?row.request_bytes:row.capacity_bytes) }}<span v-if="kind==='pvc'"> / {{ formatMemory(row.bound_capacity_bytes) }}</span></template></el-table-column>
      <el-table-column label="已用 / 比例" min-width="160"><template #default="{row}">{{ row.usage ? formatMemory(row.usage.used_bytes) : ['pending','sampling'].includes(statusFor(row)?.state) ? '采集中…' : '暂无数据' }}<span v-if="row.usage?.capacity_bytes"> · {{ (row.usage.used_bytes*100/row.usage.capacity_bytes).toFixed(1) }}%</span><small>{{ row.usage?.source || (kind==='pv' && row.claim_usage_source==='挂载目录估算' ? '仅有目录估算，请查看 PVC' : '') }}</small></template></el-table-column>
      <el-table-column prop="storage_class" label="StorageClass" min-width="130"/><el-table-column :label="kind==='pvc'?'绑定 PV':'绑定 PVC'" min-width="160"><template #default="{row}">{{ kind==='pvc' ? (row.pv_name || '未绑定') : row.claim_name ? `${row.claim_namespace}/${row.claim_name}` : '未绑定' }}</template></el-table-column>
      <el-table-column v-if="kind==='pvc'" label="引用 Pod" min-width="180"><template #default="{row}">{{ row.pods.map(p=>p.name).join('、') || '未使用' }}</template></el-table-column><el-table-column v-else prop="reclaim_policy" label="回收策略" min-width="100"/>
      <el-table-column label="创建时间" min-width="160"><template #default="{row}">{{ collectedAt(row.created_at) }}</template></el-table-column>
      <el-table-column label="操作" width="96"><template #default="{row}"><div class="table-actions"><el-button link type="primary" @click="open(row)">详情</el-button></div></template></el-table-column>
    </el-table>
    <div class="table-pagination"><el-pagination v-model:current-page="page" :page-size="10" :total="total" layout="total, prev, pager, next" @current-change="load"/></div>

    <el-drawer :model-value="!!selected" size="min(760px, 96vw)" append-to-body destroy-on-close @close="close">
      <template #header>
        <div class="drawer-heading">
          <span class="drawer-eyebrow">{{ kind === 'pvc' ? 'PERSISTENT VOLUME CLAIM' : 'PERSISTENT VOLUME' }}</span>
          <strong>{{ selected?.name || (kind === 'pvc' ? 'PVC 详情' : 'PV 详情') }}</strong>
          <span v-if="selected" class="drawer-sub">{{ headerSub(selected) }}</span>
        </div>
      </template>
      <div v-if="selected" class="detail-body">
        <section class="detail-hero">
          <div class="hero-top">
            <el-tag :type="phaseTone(selected.phase)" effect="dark" round>{{ selected.phase || '未知状态' }}</el-tag>
            <template v-if="kind === 'pvc'">
              <el-tag :type="selected.bound_verified ? 'success' : 'warning'" effect="plain" round>{{ selected.bound_verified ? '绑定已核实' : '绑定待核实' }}</el-tag>
            </template>
            <span class="hero-hint">{{ kind === 'pvc' ? `申请 ${formatMemory(selected.request_bytes)} · 绑定 ${formatMemory(selected.bound_capacity_bytes)}` : `声明容量 ${formatMemory(selected.capacity_bytes)}` }}</span>
          </div>
          <h3>{{ selected.name }}</h3>
          <div class="hero-meta">
            <div v-if="kind === 'pvc'"><em>Namespace</em><span>{{ selected.namespace }}</span></div>
            <div><em>StorageClass</em><span>{{ selected.storage_class || '未设置' }}</span></div>
            <div><em>访问模式</em><span>{{ (selected.access_modes || []).join('、') || '未知' }}</span></div>
            <div><em>创建时间</em><span>{{ collectedAt(selected.created_at) }}</span></div>
            <div v-if="kind === 'pvc'"><em>绑定 PV</em><span class="mono">{{ selected.pv_name || '未绑定' }}</span></div>
            <div v-else><em>绑定 PVC</em><span class="mono">{{ selected.claim_name ? `${selected.claim_namespace}/${selected.claim_name}` : '未绑定' }}</span></div>
            <div v-if="kind === 'pv'"><em>回收策略</em><span>{{ selected.reclaim_policy || '未知' }}</span></div>
            <div v-if="kind === 'pv'"><em>存储来源</em><span>{{ selected.volume_source || '未知' }}</span></div>
          </div>
          <div class="hero-foot">
            <span class="mono">UID {{ selected.uid }}</span>
            <span v-if="selected.instance_id">实例 {{ selected.instance_name }} · 用户 {{ selected.owner_name }}（ID {{ selected.owner_id }}）</span>
          </div>
        </section>

        <section class="detail-section">
          <div class="section-head">
            <div><h3>容量与用量</h3><p class="hint">用量显示最近采样；目录估算不等同于底层卷已用量。</p></div>
          </div>
          <div class="storage-grid">
            <article class="resource-card">
              <div class="res-head">
                <span class="res-badge">{{ kind === 'pvc' ? '申请容量' : '声明容量' }}</span>
                <strong>{{ formatMemory(capacityOf(selected)) }}</strong>
              </div>
              <div class="res-bar res-bar-static"><i :style="{ width: '100%' }"></i></div>
              <dl class="res-facts">
                <div v-if="kind === 'pvc'"><dt>绑定容量</dt><dd>{{ formatMemory(selected.bound_capacity_bytes) }}</dd></div>
                <div v-else><dt>绑定状态</dt><dd>{{ selected.claim_name ? '已绑定 PVC' : '尚未绑定' }}</dd></div>
                <div><dt>访问模式</dt><dd>{{ (selected.access_modes || []).join('、') || '未知' }}</dd></div>
                <div><dt>StorageClass</dt><dd>{{ selected.storage_class || '未设置' }}</dd></div>
              </dl>
            </article>
            <article class="resource-card res-usage">
              <div class="res-head">
                <span class="res-badge">已用容量</span>
                <strong>{{ selected.usage ? formatMemory(selected.usage.used_bytes) : pendingState(selected) ? '采集中…' : '暂无数据' }}</strong>
              </div>
              <div class="res-bar" :class="{ 'res-bar-unknown': !selected.usage }" :title="selected.usage ? `${usageSource(selected)} / ${usageBase(selected) ? formatMemory(usageBase(selected)) : '容量未知'}` : '用量暂不可用'">
                <i :style="{ width: `${usagePercentOf(selected) ?? 0}%` }"></i>
              </div>
              <dl class="res-facts">
                <div><dt>使用率</dt><dd>{{ usageRate(selected) }}</dd></div>
                <div><dt>数据来源</dt><dd>{{ usageSource(selected) }}</dd></div>
                <div><dt>采样时间</dt><dd>{{ selected.usage ? collectedAt(selected.usage.collected_at) : '—' }}</dd></div>
              </dl>
              <p v-if="pendingState(selected)" class="card-hint">正在采集用量…</p>
              <p v-if="estimateOnly(selected)" class="card-hint">挂载目录估算受共享、硬链接及并发写入影响，不代表 PV 精确用量。</p>
            </article>
          </div>
        </section>

        <section class="detail-section">
          <div class="section-head">
            <div><h3>引用与调度</h3><p class="hint">{{ kind === 'pvc' ? '挂载该 PVC 的 Pod。' : '使用该 PV 的 Pod 及节点调度约束。' }}</p></div>
          </div>
          <div class="info-card">
            <div class="info-row">
              <em>引用 Pod</em>
              <div class="chip-list">
                <el-tag v-for="pod in selected.pods || []" :key="pod.uid || pod.name" effect="plain" round size="small" class="pod-chip">{{ pod.name }}</el-tag>
                <span v-if="!selected.pods?.length" class="muted">{{ kind === 'pvc' ? '未使用' : '未使用或未知' }}</span>
              </div>
            </div>
            <template v-if="kind === 'pv'">
              <div class="info-row">
                <em>节点亲和性</em>
                <pre v-if="selected.node_affinity" class="code-block" aria-label="节点亲和性 JSON">{{ formatAffinity(selected.node_affinity) }}</pre>
                <span v-else class="muted">未设置 / 未知</span>
              </div>
            </template>
          </div>
        </section>

        <section class="detail-section">
          <div class="section-head">
            <div><h3>事件</h3><p class="hint">{{ selected.events === null ? '事件暂不可用' : `共 ${(selected.events || []).length} 条` }}</p></div>
          </div>
          <div v-if="selected.events === null" class="empty-card">事件暂不可用</div>
          <div v-else class="detail-table">
            <el-table :data="selected.events || []" empty-text="暂无事件">
              <el-table-column label="原因" min-width="120"><template #default="{row}"><el-tag :type="eventTone(row.reason)" effect="light" round size="small">{{ row.reason || '未知' }}</el-tag></template></el-table-column>
              <el-table-column prop="message" label="信息" min-width="260"/>
              <el-table-column label="时间" min-width="160"><template #default="{row}">{{ collectedAt(row.time) }}</template></el-table-column>
            </el-table>
          </div>
        </section>
      </div>
    </el-drawer>
  </div>
</template>
<style scoped>
.storage-filters { display:flex; flex-wrap:wrap; gap:10px; padding:16px; }
.storage-filters .el-input { width:180px; }
.hint { padding:0 16px; color:var(--text-secondary); }
small { display:block; color:var(--text-secondary); }
.name-strong { font-weight:600; color:var(--text-primary); overflow-wrap:anywhere; }

/* ---------- Detail drawer ---------- */
.drawer-heading { display:flex; flex-direction:column; gap:4px; min-width:0; }
.drawer-eyebrow { font-family:var(--font-mono); font-size:10px; font-weight:600; letter-spacing:.16em; color:var(--primary); }
.drawer-heading strong { font-family:var(--font-display); font-size:19px; font-weight:700; letter-spacing:-.02em; color:var(--text-primary); overflow-wrap:anywhere; }
.drawer-sub { color:var(--text-secondary); font-size:12px; }

.detail-body { display:flex; flex-direction:column; gap:20px; }

.detail-hero {
  position:relative;
  overflow:hidden;
  padding:20px;
  border:1px solid var(--border);
  border-radius:16px;
  background:linear-gradient(135deg,#f6f4ff 0%,#f1fbf8 62%,#ffffff 100%);
  box-shadow:var(--panel-shadow);
}
.detail-hero::before { content:''; position:absolute; inset:0 0 auto; height:3px; background:linear-gradient(90deg,var(--primary),var(--accent)); }
.hero-top { display:flex; align-items:center; flex-wrap:wrap; gap:8px; }
.hero-hint { color:var(--text-secondary); font-size:12.5px; }
.detail-hero h3 { margin:12px 0 14px; font-family:var(--font-display); font-size:22px; font-weight:700; letter-spacing:-.02em; color:var(--text-primary); overflow-wrap:anywhere; }
.hero-meta { display:grid; grid-template-columns:repeat(auto-fit,minmax(160px,1fr)); gap:12px 18px; }
.hero-meta em { display:block; font-style:normal; margin-bottom:3px; font-family:var(--font-mono); font-size:10.5px; letter-spacing:.1em; text-transform:uppercase; color:var(--text-secondary); }
.hero-meta span { display:block; font-size:13px; color:var(--text-primary); overflow-wrap:anywhere; }
.hero-meta .mono { font-family:var(--font-mono); font-size:12px; line-height:1.55; }
.hero-foot { display:flex; flex-wrap:wrap; gap:8px 16px; margin-top:16px; padding-top:12px; border-top:1px dashed var(--border-strong); color:var(--text-secondary); font-size:12px; }
.hero-foot .mono { font-family:var(--font-mono); font-size:11.5px; overflow-wrap:anywhere; }

.detail-section { display:flex; flex-direction:column; gap:12px; }
.section-head { display:flex; align-items:flex-end; justify-content:space-between; flex-wrap:wrap; gap:12px; }
.section-head h3 { margin:0; font-family:var(--font-display); font-size:16px; font-weight:700; letter-spacing:-.015em; color:var(--text-primary); }
.section-head .hint { margin:6px 0 0; padding:0; }

.storage-grid { display:grid; grid-template-columns:repeat(2,minmax(0,1fr)); gap:12px; }
.resource-card { display:flex; flex-direction:column; padding:16px; border:1px solid var(--border); border-radius:14px; background:var(--surface); box-shadow:0 1px 2px rgb(21 27 53 / 4%); --res-tone:var(--primary); --res-soft:var(--primary-soft); }
.res-usage { --res-tone:var(--accent-strong); --res-soft:var(--accent-soft); }
.res-head { display:flex; align-items:center; justify-content:space-between; gap:10px; }
.res-badge { display:inline-flex; align-items:center; padding:3px 9px; border-radius:999px; font-family:var(--font-mono); font-size:11px; font-weight:700; letter-spacing:.06em; color:var(--res-tone); background:var(--res-soft); }
.res-head strong { font-family:var(--font-display); font-size:20px; font-weight:700; letter-spacing:-.02em; color:var(--text-primary); font-variant-numeric:tabular-nums; }
.res-bar { margin:12px 0 14px; height:7px; border-radius:999px; background:var(--track); overflow:hidden; }
.res-bar-static i { background:linear-gradient(90deg,var(--primary),var(--primary)); opacity:.35; }
.res-bar-unknown { background:repeating-linear-gradient(45deg,var(--track),var(--track) 4px,transparent 4px,transparent 8px); }
.res-bar i { display:block; height:100%; border-radius:999px; background:linear-gradient(90deg,var(--res-tone),var(--accent)); transition:width .3s ease; }
.res-facts { display:grid; grid-template-columns:repeat(3,minmax(0,1fr)); gap:10px; margin:0; }
.res-facts dt { margin-bottom:3px; font-size:11px; color:var(--text-secondary); }
.res-facts dd { margin:0; font-size:13px; font-weight:600; color:var(--text-primary); font-variant-numeric:tabular-nums; overflow-wrap:anywhere; }
.card-hint { margin:10px 0 0; padding:0; color:var(--text-secondary); font-size:12px; line-height:1.55; }

.info-card { display:flex; flex-direction:column; gap:14px; padding:16px; border:1px solid var(--border); border-radius:14px; background:var(--surface); box-shadow:0 1px 2px rgb(21 27 53 / 4%); }
.info-row { display:flex; flex-direction:column; gap:8px; min-width:0; }
.info-row em { font-style:normal; font-family:var(--font-mono); font-size:10.5px; letter-spacing:.1em; text-transform:uppercase; color:var(--text-secondary); }
.chip-list { display:flex; flex-wrap:wrap; gap:6px; }
.pod-chip { font-family:var(--font-mono); font-size:11.5px; max-width:100%; overflow:hidden; text-overflow:ellipsis; }
.muted { color:var(--text-secondary); font-size:13px; }
.code-block { margin:0; padding:14px; max-height:220px; overflow:auto; border:1px solid #1b2742; border-radius:12px; background:#101828; color:#dbe6f5; font-family:var(--font-mono); font-size:11.5px; line-height:1.65; white-space:pre-wrap; overflow-wrap:anywhere; }

.detail-table { border:1px solid var(--border); border-radius:14px; overflow:hidden; background:var(--surface); }
.empty-card { padding:26px; border:1px dashed var(--border-strong); border-radius:14px; background:var(--surface-muted); color:var(--text-secondary); font-size:13px; text-align:center; }

@media (max-width: 767px) {
  .storage-grid { grid-template-columns:1fr; }
  .res-facts, .hero-meta { grid-template-columns:1fr 1fr; }
  .storage-filters .el-input { width:100%; }
}
</style>
