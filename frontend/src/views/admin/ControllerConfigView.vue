<script setup>
import { computed, onMounted, onUnmounted, reactive, ref, watch } from 'vue'
import { parseAllDocuments } from 'yaml'
import { ElMessage, ElMessageBox } from 'element-plus'
import { listControllers, readController, checkController, saveController } from '../../api/platformManagement'
import { collectedAt } from '../../utils/monitoring'

const filters = reactive({ keyword:'', namespace:'', kind:'' })
const rows = ref([]), total = ref(0), page = ref(1), busy = ref(false), failure = ref(''), unavailable = ref([]), collected = ref(null)
const selected = ref(null), text = ref(''), original = ref(''), loading = ref(false), saving = ref(false), checked = ref(null), editError = ref(''), outcome = ref(''), locked = ref(false)
const diff = computed(() => {
  const before=original.value.split('\n'), after=text.value.split('\n'); let start=0, end=0
  while(start<before.length && start<after.length && before[start]===after[start]) start++
  while(end<before.length-start && end<after.length-start && before[before.length-1-end]===after[after.length-1-end]) end++
  const lines=[...before.slice(start,before.length-end).map(x=>'- '+x),...after.slice(start,after.length-end).map(x=>'+ '+x)]
  return lines.slice(0,300).join('\n')+(lines.length>300?'\n…差异过长，已截断':'')
})
const diffRows = computed(() => diff.value ? diff.value.split('\n').map(line => ({
  tone: line.startsWith('+ ') ? 'add' : line.startsWith('- ') ? 'del' : 'note', line
})) : [])
const kindTone = kind => ({ Deployment: 'primary', StatefulSet: 'success', CronJob: 'warning', Job: 'info' }[kind] || 'info')
let requestVersion = 0, followTimer, followVersion = 0
const kinds = ['Deployment','StatefulSet','CronJob','Job']
async function load() {
  const version = ++requestVersion; busy.value = true
  try { const {data} = await listControllers({...filters,page:page.value,page_size:10}); if (version!==requestVersion) return; rows.value=data.items; total.value=data.total; unavailable.value=data.unavailable; collected.value=data.collected_at; failure.value='' }
  catch { if (version===requestVersion) failure.value='控制器暂不可用，请重试' }
  finally { if (version===requestVersion) busy.value=false }
}
function search() { page.value=1; load() }
async function open(row) {
  clearTimeout(followTimer); const version=++followVersion
  selected.value=row; text.value=''; original.value=''; loading.value=true; editError.value=''; checked.value=null; outcome.value=''; locked.value=false
  try { const {data}=await readController(row); if(version!==followVersion)return; selected.value=data; text.value=data.yaml; original.value=data.yaml }
  catch (error) { if(version===followVersion) editError.value=error.response?.data?.detail || '读取控制器失败' }
  finally { if(version===followVersion) loading.value=false }
}
function close() { clearTimeout(followTimer); followVersion++; selected.value=null }
function follow(target, oldVersion) {
  const version=++followVersion; let attempts=0
  const poll=async()=>{
    if(version!==followVersion)return
    attempts++
    try {
      const {data}=await readController(target)
      if(version!==followVersion)return
      if(data.resource_version!==oldVersion) {
        if(data.progress==='failed') { outcome.value='配置已提交，控制器报告更新失败，请检查实际状态。';return }
        if(data.progress==='completed') { outcome.value='控制器报告更新完成。';return }
        if(data.kind==='CronJob') { outcome.value='配置已提交，后续任务将按控制器新配置创建。';return }
        outcome.value=data.progress==='unknown' ? '配置已提交，更新状态未知。' : '配置已提交，更新进行中。'
      }
    } catch { if(version===followVersion) outcome.value='配置已提交，暂时无法读取更新状态。' }
    if(attempts>=12) { outcome.value+=' 请稍后重新加载查看。'; return }
    followTimer=setTimeout(poll,5000)
  }
  followTimer=setTimeout(poll,5000)
}
watch(text, () => { checked.value=null })
function body() { return { uid:selected.value.uid, resource_version:selected.value.resource_version, yaml:text.value } }
async function check() {
  editError.value=''; checked.value=null
  try {
    const docs=parseAllDocuments(text.value, { maxAliasCount: 0 })
    if (docs.length!==1 || docs[0].errors.length) throw new Error(docs[0]?.errors[0]?.message || '需要一个 YAML 对象')
    loading.value=true
    const {data}=await checkController(selected.value,body()); checked.value=data.changed_fields
  } catch (error) { editError.value=error.response?.data?.detail || error.message || '检查失败' }
  finally { loading.value=false }
}
async function save() {
  if (!checked.value?.length || saving.value) return
  const target=selected.value
  try { await ElMessageBox.confirm(`将更新 ${target.namespace} / ${target.kind} / ${target.name}，可能影响该控制器的所有副本和平台服务。PVC 或挂载变更可能影响数据。\n变更字段：${checked.value.join('、')}`, '确认保存配置', {type:'warning',confirmButtonText:'确认保存'}) }
  catch { return }
  saving.value=true; editError.value=''
  try {
    const {data}=await saveController(target,body())
    outcome.value=data.status==='unchanged' ? '配置未变更' : '配置已提交，实际更新状态请重新加载查看。'
    ElMessage.success(outcome.value); checked.value=null; locked.value=true; load()
    if(data.status==='submitted' && selected.value?.uid===target.uid) follow(target,target.resource_version)
  } catch (error) {
    editError.value = !error.response || error.response.status>=500 ? '提交结果未知，请重新加载确认；不要重复提交。' : (error.response.data?.detail || '保存失败')
    checked.value=null; if (!error.response || error.response.status>=500 || error.response.status===409) locked.value=true
  } finally { saving.value=false }
}
onMounted(load)
onUnmounted(()=>{clearTimeout(followTimer);followVersion++;requestVersion++})
</script>

<template>
  <main>
    <div class="page-heading"><div><h1>控制器配置</h1><p>查看和管理平台服务控制器的当前配置。</p></div><el-button :loading="busy" @click="load">刷新</el-button></div>
    <p class="hint collected">最近采集：{{ collectedAt(collected) }}</p>
    <el-alert v-if="failure" :title="failure" type="error" :closable="false" />
    <el-alert v-if="unavailable.length" :title="`部分控制器不可用：${unavailable.join('、')}`" type="warning" :closable="false" />
    <section class="table-surface">
      <div class="filters"><el-input v-model.trim="filters.keyword" placeholder="名称" clearable @keyup.enter="search"/><el-input v-model.trim="filters.namespace" placeholder="Namespace" clearable @keyup.enter="search"/><el-select v-model="filters.kind" placeholder="类型" clearable><el-option v-for="kind in kinds" :key="kind" :label="kind" :value="kind" /></el-select><el-button type="primary" @click="search">筛选</el-button></div>
      <el-table v-loading="busy" :data="rows" empty-text="没有符合条件的控制器">
        <el-table-column prop="name" label="名称" min-width="180"/><el-table-column prop="namespace" label="Namespace" min-width="130"/><el-table-column prop="kind" label="类型" min-width="130"/>
        <el-table-column label="状态" min-width="190"><template #default="{row}"><span>{{ {completed:'更新完成',updating:'更新进行中',failed:'更新失败',submitted:'配置已提交',unknown:'状态未知'}[row.progress] }} · </span><span v-if="row.kind==='Job'">{{ row.terminal ? '已结束（只读）' : '运行中或待执行' }} · 成功 {{ row.succeeded ?? '未知' }} / 失败 {{ row.failed ?? '未知' }}</span><span v-else-if="row.kind==='CronJob'">最近调度 {{ collectedAt(row.last_schedule_time) }}</span><span v-else>就绪 {{ row.ready ?? '未知' }} / 期望 {{ row.desired ?? '未知' }} · {{ row.strategy || '默认策略' }}</span></template></el-table-column>
        <el-table-column label="创建时间" min-width="160"><template #default="{row}">{{ collectedAt(row.created_at) }}</template></el-table-column><el-table-column label="操作" width="110"><template #default="{row}"><div class="table-actions"><el-button link type="primary" @click="open(row)">{{ row.terminal ? '查看' : '配置' }}</el-button></div></template></el-table-column>
      </el-table>
      <div class="table-pagination"><el-pagination v-model:current-page="page" :page-size="10" :total="total" layout="total, prev, pager, next" @current-change="load"/></div>
    </section>

    <el-drawer :model-value="!!selected" size="min(1000px, 96vw)" append-to-body destroy-on-close class="controller-drawer" @close="close">
      <template #header>
        <div class="drawer-heading">
          <span class="drawer-eyebrow">CONTROLLER CONFIG</span>
          <strong>{{ selected?.name || '控制器配置' }}</strong>
          <span v-if="selected" class="drawer-sub">{{ selected.kind }} · {{ selected.namespace }}</span>
        </div>
      </template>
      <div v-if="loading && !text" class="config-loading"><el-skeleton :rows="8" animated /></div>
      <div v-else-if="selected" class="config-body">
        <section class="config-hero">
          <div class="hero-top">
            <el-tag :type="kindTone(selected.kind)" effect="light" round>{{ selected.kind }}</el-tag>
            <el-tag v-if="selected.terminal" type="info" effect="plain" round>只读</el-tag>
            <span class="hero-name">{{ selected.name }}</span>
          </div>
          <dl class="hero-meta">
            <div><dt>Namespace</dt><dd>{{ selected.namespace }}</dd></div>
            <div><dt>Resource Version</dt><dd class="mono">{{ selected.resource_version }}</dd></div>
            <div><dt>观察代次 / 期望代次</dt><dd>{{ selected.observed_generation ?? '未知' }} / {{ selected.generation ?? '未知' }}</dd></div>
            <div class="wide"><dt>UID</dt><dd class="mono">{{ selected.uid }}</dd></div>
          </dl>
          <p class="guide-note">Deployment 模板修改可能触发更新；StatefulSet 遵循更新策略；CronJob 只影响后续任务；Job 的不可变字段由 Kubernetes 校验。</p>
        </section>

        <div v-if="editError || outcome" class="config-alerts">
          <el-alert v-if="editError" :title="editError" type="error" :closable="false"/>
          <el-alert v-if="outcome" :title="outcome" type="info" :closable="false"/>
        </div>

        <section class="editor-section">
          <div class="section-heading">
            <div>
              <h3>YAML 配置</h3>
              <p class="hint">{{ selected.terminal ? '已结束的 Job 配置为只读。' : '修改后先检查差异，再确认保存；保存会更新集群中的控制器。' }}</p>
            </div>
            <span class="editor-state" :class="{ readonly: selected.terminal, locked: locked && !selected.terminal }">
              {{ selected.terminal ? '只读' : locked ? '已锁定 · 请重新加载' : '可编辑' }}
            </span>
          </div>
          <div class="yaml-panel">
            <div class="yaml-bar">
              <span class="yaml-dots"><i></i><i></i><i></i></span>
              <span class="yaml-file">{{ selected.kind.toLowerCase() }}.yaml</span>
              <span class="yaml-bar-hint">{{ text ? text.split('\n').length : 0 }} 行</span>
            </div>
            <el-input v-model="text" type="textarea" :rows="24" :readonly="selected.terminal || locked" aria-label="控制器 YAML" class="yaml-editor" />
          </div>
        </section>

        <section v-if="checked" class="change-panel">
          <div class="change-head">
            <div>
              <h3>变更预览</h3>
              <p class="hint">以下是本次修改涉及的字段与差异，请核对后再保存。</p>
            </div>
            <span class="count-pill" :class="{ empty: !checked.length }">{{ checked.length ? `${checked.length} 项变更` : '无变更' }}</span>
          </div>
          <template v-if="checked.length">
            <div class="field-chips" aria-label="变更字段"><span v-for="field in checked" :key="field">{{ field }}</span></div>
            <div class="diff-shell">
              <div class="diff-bar">DIFF · 差异预览</div>
              <div class="diff-body" role="region" aria-label="YAML 差异"><code v-for="(row, index) in diffRows" :key="index" :class="row.tone">{{ row.line || ' ' }}</code></div>
            </div>
          </template>
          <p v-else class="hint">当前 YAML 与集群中的配置一致，没有需要保存的变更。</p>
        </section>
      </div>
      <template #footer>
        <div v-if="selected" class="drawer-actions">
          <el-button :disabled="saving" @click="open(selected)">重新加载</el-button>
          <span class="spacer"></span>
          <el-button v-if="!selected.terminal" :loading="loading" :disabled="saving || locked" @click="check">检查和预览差异</el-button>
          <el-button v-if="!selected.terminal" type="primary" :loading="saving" :disabled="!checked?.length || loading || locked" @click="save">保存</el-button>
        </div>
      </template>
    </el-drawer>
  </main>
</template>
<style scoped>
.filters { display:flex; flex-wrap:wrap; align-items:center; gap:10px; margin-bottom:16px; padding:12px; border:1px solid var(--border); border-radius:14px; background:var(--surface-muted); }
.filters .el-input,.filters .el-select { width:200px; }
.filters .el-button { margin-left:auto; }
.hint { color:var(--text-secondary); font-size:12.5px; line-height:1.65; overflow-wrap:anywhere; }
.collected { margin:0 0 14px; }

/* ---------- Config drawer ---------- */
.drawer-heading { display:flex; flex-direction:column; gap:4px; min-width:0; }
.drawer-eyebrow { font-family:var(--font-mono); font-size:10px; font-weight:600; letter-spacing:.16em; color:var(--primary); }
.drawer-heading strong { font-family:var(--font-display); font-size:19px; font-weight:700; letter-spacing:-.02em; color:var(--text-primary); overflow-wrap:anywhere; }
.drawer-sub { color:var(--text-secondary); font-family:var(--font-mono); font-size:12px; overflow-wrap:anywhere; }
.config-loading { padding:6px 2px; }
.config-body { display:flex; flex-direction:column; gap:18px; }

.config-hero { position:relative; overflow:hidden; padding:20px; border:1px solid var(--border); border-radius:16px; background:linear-gradient(135deg,#f6f4ff 0%,#f1fbf8 62%,#ffffff 100%); box-shadow:var(--panel-shadow); }
.config-hero::before { content:''; position:absolute; inset:0 0 auto; height:3px; background:linear-gradient(90deg,var(--primary),var(--accent)); }
.hero-top { display:flex; align-items:center; flex-wrap:wrap; gap:10px; }
.hero-name { font-family:var(--font-display); font-size:22px; font-weight:700; letter-spacing:-.02em; color:var(--text-primary); overflow-wrap:anywhere; }
.hero-meta { display:grid; grid-template-columns:repeat(auto-fit,minmax(150px,1fr)); gap:14px 18px; margin:18px 0 0; }
.hero-meta > div { min-width:0; }
.hero-meta dt { margin:0 0 4px; font-family:var(--font-mono); font-size:10.5px; letter-spacing:.1em; text-transform:uppercase; color:var(--text-secondary); }
.hero-meta dd { margin:0; font-size:13px; color:var(--text-primary); overflow-wrap:anywhere; }
.hero-meta dd.mono { font-family:var(--font-mono); font-size:11.5px; line-height:1.55; }
.hero-meta .wide { grid-column:1 / -1; }
.guide-note { margin:18px 0 0; padding:10px 12px; border-left:3px solid var(--primary); border-radius:0 10px 10px 0; background:rgb(91 76 240 / 6%); color:var(--text-secondary); font-size:12.5px; line-height:1.65; overflow-wrap:anywhere; }

.config-alerts { display:flex; flex-direction:column; gap:10px; }

.editor-section { display:flex; flex-direction:column; gap:12px; }
.section-heading { display:flex; align-items:flex-start; justify-content:space-between; flex-wrap:wrap; gap:12px; }
.section-heading h3 { margin:0; font-family:var(--font-display); font-size:16px; font-weight:700; letter-spacing:-.015em; color:var(--text-primary); }
.section-heading .hint { margin:5px 0 0; }
.editor-state { display:inline-flex; align-items:center; padding:5px 11px; border-radius:999px; background:var(--accent-soft); color:var(--accent-strong); font-size:11.5px; font-weight:700; white-space:nowrap; }
.editor-state.readonly { background:var(--info-soft); color:var(--info); }
.editor-state.locked { background:var(--warning-soft); color:var(--warning); }

.yaml-panel { border:1px solid #1b2742; border-radius:16px; overflow:hidden; background:#101828; box-shadow:0 14px 34px -22px rgb(16 24 40 / 65%); }
.yaml-bar { display:flex; align-items:center; gap:10px; padding:10px 14px; background:#162136; border-bottom:1px solid #1e2a45; color:#93a4c3; font-family:var(--font-mono); font-size:11.5px; }
.yaml-dots { display:inline-flex; gap:5px; }
.yaml-dots i { width:8px; height:8px; border-radius:50%; background:#3a4a6b; }
.yaml-dots i:first-child { background:#e0697a; }
.yaml-dots i:nth-child(2) { background:#e3a64a; }
.yaml-dots i:nth-child(3) { background:#3fbf9b; }
.yaml-file { font-weight:600; color:#c4d0e6; overflow-wrap:anywhere; }
.yaml-bar-hint { margin-left:auto; color:#7b8bab; white-space:nowrap; }
.yaml-editor { display:block; }
.yaml-editor :deep(.el-textarea__inner) {
  padding:14px 16px;
  border:0;
  border-radius:0;
  background:transparent;
  box-shadow:none !important;
  color:#dbe6f5;
  caret-color:#8ef2e2;
  font-family:var(--font-mono);
  font-size:12.5px;
  line-height:1.7;
  resize:vertical;
}
.yaml-editor :deep(.el-textarea__inner::selection) { background:rgb(91 76 240 / 45%); }
.yaml-editor :deep(.el-textarea__inner:read-only) { color:#aebbd2; }
.yaml-editor :deep(.el-textarea__inner:focus-visible) { outline:2px solid var(--accent); outline-offset:-2px; }

.change-panel { padding:16px; border:1px solid var(--border); border-radius:16px; background:var(--surface); box-shadow:0 1px 2px rgb(21 27 53 / 4%); }
.change-head { display:flex; align-items:flex-start; justify-content:space-between; flex-wrap:wrap; gap:12px; }
.change-head h3 { margin:0; font-family:var(--font-display); font-size:16px; font-weight:700; letter-spacing:-.015em; color:var(--text-primary); }
.change-head .hint { margin:5px 0 0; }
.count-pill { display:inline-flex; align-items:center; padding:4px 11px; border-radius:999px; background:var(--primary-soft); color:var(--primary); font-family:var(--font-mono); font-size:11.5px; font-weight:700; white-space:nowrap; }
.count-pill.empty { background:var(--surface-muted); color:var(--text-secondary); }
.field-chips { display:flex; flex-wrap:wrap; gap:8px; margin-top:14px; }
.field-chips span { padding:4px 10px; border:1px solid #dcd7ff; border-radius:8px; background:var(--primary-soft); color:var(--primary); font-family:var(--font-mono); font-size:11.5px; font-weight:600; overflow-wrap:anywhere; }
.diff-shell { margin-top:14px; border:1px solid #1b2742; border-radius:12px; overflow:hidden; background:#101828; }
.diff-bar { padding:8px 14px; background:#162136; border-bottom:1px solid #1e2a45; color:#93a4c3; font-family:var(--font-mono); font-size:11px; letter-spacing:.08em; }
.diff-body { display:flex; flex-direction:column; max-height:240px; overflow:auto; padding:10px 0; }
.diff-body code { display:block; padding:1px 14px; color:#c4d0e6; font-family:var(--font-mono); font-size:12px; line-height:1.6; white-space:pre-wrap; overflow-wrap:anywhere; }
.diff-body code.add { color:#7fe3c0; background:rgb(63 191 155 / 10%); }
.diff-body code.del { color:#f4a4ae; background:rgb(224 105 122 / 10%); }
.diff-body code.note { color:#93a4c3; font-style:italic; }

.drawer-actions { display:flex; flex-wrap:wrap; align-items:center; gap:8px; width:100%; }
.drawer-actions .spacer { flex:1 1 auto; }

@media (max-width: 767px) {
  .filters { padding:12px; }
  .filters .el-input,.filters .el-select { width:100%; }
  .filters .el-button { margin-left:0; width:100%; }
  .hero-meta { grid-template-columns:1fr 1fr; }
  .drawer-actions .spacer { display:none; }
  .drawer-actions .el-button { flex:1 1 auto; }
}
</style>
