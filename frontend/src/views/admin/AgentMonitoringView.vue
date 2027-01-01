<script setup>
import RetrievalStepDetails from '../../components/RetrievalStepDetails.vue'
import { retrievalName, summary as retrievalSummary } from '../../utils/retrieval'
import { computed, onMounted, onUnmounted, ref } from 'vue'
import { useRoute } from 'vue-router'
import { useUserStore } from '../../stores/user'
import { monitoringApi } from '../../api/agent'
import { coverage, tokenCoverage, traceTiming, formatRunTime, formatTokens, loadRunPage, rate, runPageSize, runStatus, seconds, statusTone, tokenHint, traceName } from '../../utils/agent-monitoring'
import { statusLabel } from '../../utils/platformOperation'

import client from '../../api/client'
const healthLabels={normal:'正常',failed:'失败',degraded:'已降级',partial:'部分完成',interrupted:'已中断',unknown:'未采集',in_progress:'进行中',recovered:'已恢复',cancelled:'已取消'}
const healthFilter=ref(''),diagnosis=ref()
function locate(id) {
  const node=document.getElementById('trace-'+id)
  if(node){node.open=true;node.scrollIntoView({block:'center'});node.querySelector('summary')?.focus()}
}
const admin = useUserStore().hasRole('admin')
const route = useRoute()
const api = monitoringApi(admin)
const days = ref(7), userId = ref(), page = ref(1), loading = ref(false), failed = ref(false)
const metrics = ref(), rows = ref([]), total = ref(0)
const ranges = [[1,'近 24 小时'], [7,'近 7 天'], [30,'近 30 天'], [90,'近 90 天'], [0,'全部保留记录']]
const fields = [['input_tokens','输入'], ['output_tokens','输出'], ['total_tokens','总计']]
const final = ['succeeded','failed','partial','cancelled','interrupted']
const units = { search_units:'搜索单位', documents:'文档', requests:'请求' }
const source = { provider_response:'服务商响应', provider_sdk:'服务商 SDK', missing:'未提供' }
const state = s => ({ started:'进行中', warning:'已降级', skipped:'已跳过', unknown:'未知' })[s] || statusLabel(s)
const errors = { MODEL_AUTH:'模型认证失败', TIMEOUT:'请求超时', DATABASE_ERROR:'数据库异常', MODEL_RATE_LIMIT:'服务商限流',
  INTENT_TRUNCATED:'模型输出达到上限，结果被截断', INTENT_EMPTY:'模型未返回分类内容',
  INTENT_JSON_INVALID:'JSON 格式错误', INTENT_DOMAIN_INVALID:'未知意图分类',
  INTENT_FIELD_MISSING:'缺少必填字段', INTENT_FIELD_EXTRA:'包含未定义字段', INTENT_SCHEMA_INVALID:'字段类型或结构不符合要求',
  NETWORK_ERROR:'网络异常', RESPONSE_ERROR:'请求或响应异常', RETRIEVAL_DEGRADED:'检索降级', AGENT_ERROR:'执行异常' }
const duration = ms => seconds(ms)
const stats = computed(() => {
  const m = metrics.value
  if (!m) return []
  return [
    ['Agent 运行次数',m.runs], ['成功率',rate(m.succeeded,m.completed_count)], ['部分完成',m.partial], ['失败',m.failed],
    ['平均执行耗时',duration(m.average_duration_ms)], ['P95 执行耗时',m.duration_samples < 20 ? '样本不足' : duration(m.p95_duration_ms)],
    ['工具调用',m.tool_calls], ['工具成功率',rate(m.tool_succeeded,m.tool_completed)], ['鉴权拒绝',m.tool_denied],
  ]
})
let revision = 0, range
async function refresh(target = 1) {
  const current = ++revision
  loading.value = true
  failed.value = false
  const query = target && range && target !== 1 ? range : {
    ...(days.value ? { days:days.value } : { scope:'all' }), until:new Date().toISOString(),
    ...(admin && userId.value ? { user_id:userId.value } : {}),
  }
  try {
    const [summary, list] = await Promise.all([api.metrics(query), loadRunPage(p => api.runs({ ...p, ...query, health:healthFilter.value||undefined }), target)])
    if (current !== revision) return
    range = query
    metrics.value = summary
    rows.value = list.items
    page.value = list.page
    total.value = list.total
  } catch {
    if (current === revision) {
      failed.value = true
      metrics.value = null
      rows.value = []
      total.value = 0
    }
  } finally { if (current === revision) loading.value = false }
}
function audit(step) {
  const precise = step?.tool_call_id
  return { path:'/admin/tools', query:{ tab:'audit', time_basis:'run', days:precise ? 0 : (range?.days || 0),
    until:precise ? new Date().toISOString() : range?.until, user_id:precise ? run.value.user_id : range?.user_id,
    run_id:precise ? run.value.id : undefined, tool_call_id:precise || undefined } }
}

const open = ref(false), run = ref(null), local = ref([]), calls = ref([]), remote = ref()
const localLoading = ref(false), remoteLoading = ref(false), localError = ref(false)
let localController, remoteController
function cancel() {
  localController?.abort()
  remoteController?.abort()
}
async function allPages(id, type, signal) {
  const result = []
  let page = 1
  while (!signal.aborted) {
    const response = await api.detail(id, type, page++, signal)
    result.push(...response.items)
    if (result.length >= response.total || !response.items.length) return { items:result, run:response.run }
  }
}
async function loadLocal() {
  localController?.abort()
  localController = new AbortController()
  const { signal } = localController
  localLoading.value = true
  localError.value = false
  try {
    const id = run.value.id
    const [steps, requests] = await Promise.all([allPages(id,'steps',signal),allPages(id,'model-calls',signal)])
    if (signal.aborted) return
    run.value = steps.run
    local.value = steps.items
    calls.value = requests.items
  } catch { if (!signal.aborted) localError.value = true }
  finally { if (!signal.aborted) localLoading.value = false }
}
async function loadRemote() {
  remoteController?.abort()
  remoteController = new AbortController()
  const { signal } = remoteController
  remoteLoading.value = true
  try {
    const data = await api.trace(run.value.id, undefined, signal)
    if (!signal.aborted) remote.value = data
  } catch {
    if (!signal.aborted) remote.value = { status:'unavailable', safe_reason:'远程链路查询失败', items:[] }
  } finally { if (!signal.aborted) remoteLoading.value = false }
}
function stepLabel(s) {
  const title = retrievalName(s.stage_code) || traceName(s.stage_code)
  if (s.stage_code !== 'tool_dispatch') return title
  const info = s.routing || {}
  const tool = s.tool_name || info['工具']?.[0]
  const labels = {list_platform_controllers:'控制器列表', get_platform_controller_usage:'实时用量', get_platform_controller_detail:'控制器详情'}
  if (!labels[tool]) return title
  const target = info['目标']?.join('、')
  const page = info['页码'] ? '第 ' + info['页码'] + ' 页' : ''
  return labels[tool] + ' · ' + ([page,target].filter(Boolean).join(' · ') || '参数未记录')
}

function openTrace(row) {
  diagnosis.value=null
  client.get((admin?'/admin':'')+'/agent/runs/'+row.id+'/diagnosis').then(({data})=>{
    if(run.value?.id===row.id)diagnosis.value=data
  }).catch(()=>{if(run.value?.id===row.id)diagnosis.value={safe_summary:'诊断信息暂不可用'}})
  cancel()
  run.value = row
  open.value = true
  remote.value = null
  local.value = []
  calls.value = []
  loadLocal()
  loadRemote()
}
const timeline = computed(() => {
  const steps = new Map(local.value.map(s => [s.id, { ...s, attempts:[] }]))
  for (const call of calls.value) {
    if (steps.has(call.step_id)) steps.get(call.step_id).attempts.push(call)
    else steps.set(call.id, { ...call, attempts:[call] })
  }
  const observations = new Map((remote.value?.items || []).map(r => [r.id,r]))
  const result = [...steps.values()].sort((a,b) => a.started_at.localeCompare(b.started_at))
  const searches = new Map()
  const latest = new Map()
  for (const s of result) {
    const parent = steps.get(s.parent_step_id)
    s.parent = parent?.tool_name || (parent && traceName(parent.stage_code))
    const group = s.parent_step_id || 'root'
    s.parallel = s.started_at < latest.get(group)
    if (s.finished_at && s.finished_at > (latest.get(group) || '')) latest.set(group, s.finished_at)
    s.remote = observations.get(s.observation_id)
    const sid = s.details?.search_id
    if (sid && !searches.has(sid)) searches.set(sid, searches.size + 1)
    s.searchNumber = searches.get(sid)
  }
  return result
})
const timing = computed(() => traceTiming(run.value, timeline.value))
const usageIssues = computed(() => {
  const timedOut = local.value.some(s => ['router_fallback','router_all','router_rules'].includes(s.stage_code) && s.error_code === 'TIMEOUT')
  return calls.value.filter(c => c.usage_completeness !== 'complete').map(c => {
    const timeout = c.stage_code === 'prompt_router' && c.status === 'cancelled' && timedOut
    const cause = timeout ? '请求超时，已降级' : (errors[c.error_code] || state(c.status))
    const detail = c.usage_source === 'missing' ? '未收到用量' : c.unit && c.total_tokens == null
      ? '仅返回其他计量单位' : '用量字段不完整或不一致'
    return traceName(c.stage_code) + ' · ' + cause + ' · ' + detail
  })
})
const remoteState = computed(() => ({ available:'已同步', partial:'部分返回', stale:'缓存数据', unavailable:'暂不可用' })[remote.value?.status])
onMounted(() => {
  refresh()
  if (typeof route.query.run_id === 'string') openTrace({ id:route.query.run_id })
})
onUnmounted(() => { revision++; cancel() })
</script>

<template>
  <main class="monitor">
    <div class="page-heading">
      <div><h1>助手监控</h1><p>{{ admin ? '平台' : '个人' }}运行记录 · 按运行创建时间统计保留数据</p></div>
      <div class="page-actions">
        <el-input-number v-if="admin" v-model="userId" :min="1" :precision="0" :controls="false" placeholder="全部用户 ID" aria-label="用户 ID" @change="refresh()" />
        <el-select v-model="healthFilter" clearable placeholder="运行健康状态" style="width:150px" @change="refresh()">
          <el-option v-for="(v,k) in healthLabels" :key="k" :label="v" :value="k"/>
        </el-select>
        <el-select v-model="days"  aria-label="时间范围" style="width: 150px" @change="refresh()">
          <el-option v-for="[n,label] in ranges" :key="n" :value="n" :label="label" />
        </el-select>
        <el-button :loading="loading" @click="refresh()">刷新</el-button>
      </div>
    </div>
    <el-alert v-if="failed" type="error" :closable="false" title="统计加载失败，请刷新重试" />
    <div v-loading="loading">
      <template v-if="metrics">
        <el-alert v-if="metrics.incomplete_runs" type="warning" :closable="false"
          :title="metrics.incomplete_runs + ' 次运行的用量记录存在缺失，以下仅展示已知数据。'" />
        <div class="stats">
          <div v-for="[label,value] in stats" :key="label" class="stat-card">
            <span>{{ label }}</span>
            <router-link v-if="admin && label==='工具调用'" :to="audit()" aria-label="查看工具审计">{{ value }} ↗</router-link>
            <strong v-else>{{ value }}</strong>
          </div>
        </div>
        <div class="usage">
          <section v-for="kind in ['llm','reranker']" :key="kind" class="table-surface">
            <h2>{{ kind==='llm' ? 'LLM' : '重排序' }} · {{ metrics[kind].calls }} 次调用</h2>
            <div class="numbers">
              <div v-for="[key,label] in kind==='llm' ? fields : fields.slice(2)" :key="key" :title="tokenHint(metrics[kind][key],metrics[kind])">
                {{ label }} Token<strong>{{ formatTokens(metrics[kind][key]) }}</strong>
              </div>
              <div v-for="(n,u) in metrics[kind].units" :key="u">{{ units[u] }}<strong>{{ n }}</strong></div>
            </div>
            <small>{{ coverage(metrics[kind]) }} · 已获取 {{ metrics[kind].available_calls }} 次用量，缺失 {{ metrics[kind].missing_calls }} 次
              <template v-if="metrics[kind].legacy_runs"> · 另含 {{ metrics.legacy_runs }} 次历史运行</template>
            </small>
          </section>
        </div>
        <details class="note"><summary>统计口径与样本</summary>
          成功率按成功、失败和部分完成共 {{ metrics.completed_count }} 次计算。另有取消 {{ metrics.cancelled }} 次，中断 {{ metrics.interrupted }} 次，进行中 {{ metrics.active_runs }} 次。
          执行耗时扣除已记录的审批等待，共 {{ metrics.duration_samples }} 个样本，P95 至少需要 20 个样本。
          工具成功率按授权通过且成功、失败或超时的 {{ metrics.tool_completed }} 次调用计算。
          Token 取服务商已提供的各项小计，历史汇总缺少逐次调用记录。向量化由平台提供。
        </details>
      </template>
      <section class="table-surface">
        <div class="table-heading"><h2>最近运行</h2></div>
        <el-table :data="rows" :empty-text="failed ? '加载失败' : '暂无运行记录'">
          <el-table-column label="创建时间" min-width="170"><template #default="{row}">{{ formatRunTime(row.created_at) }}</template></el-table-column>
          <el-table-column v-if="admin" prop="username" label="用户名" min-width="100" show-overflow-tooltip />
          <el-table-column label="状态" min-width="106"><template #default="{row}"><el-tag :type="statusTone(row.status)">{{ runStatus(row.status) }}</el-tag></template></el-table-column>
          <el-table-column label="健康状态 / 异常摘要" min-width="155"><template #default="{row}">{{ healthLabels[row.health_status]||'未采集' }} {{ row.error_code }}</template></el-table-column>
          <el-table-column label="执行耗时"  min-width="110"><template #default="{row}">{{ duration(row.duration_ms) }}</template></el-table-column>
          <el-table-column v-for="[key,label] in fields" :key="key" :label="'LLM '+label+' Token'" min-width="146" align="right">
            <template #default="{row}"><span :title="tokenHint(row.llm[key],row.llm)">{{ formatTokens(row.llm[key]) }}</span></template>
          </el-table-column>
          <el-table-column label="LLM Token 统计" min-width="205"><template #default="{row}">{{ row.accounting_incomplete ? '记录缺失' : final.includes(row.status) ? tokenCoverage(row.llm) : '统计中' }}</template></el-table-column>
          <el-table-column label="链路" fixed="right" width="70"><template #default="{row}"><el-button link type="primary" @click="openTrace(row)">查看</el-button></template></el-table-column>
        </el-table>
        <div class="table-pagination"><el-pagination :current-page="page" :page-size="runPageSize" :total="total" layout="prev, pager, next" @current-change="refresh" /></div>
      </section>
    </div>
    <el-dialog v-model="open" align-center append-to-body title="链路详情" width="min(900px, 95vw)" @close="cancel">
      <div v-if="run" class="detail">
        <strong>{{ runStatus(run.status) }} · 执行耗时 {{ duration(run.duration_ms) }}</strong>
        <section v-if="run.llm" class="token-summary">
          <strong>LLM Token {{ tokenCoverage(run.llm) }}</strong>
          <div class="token-values">
            <span v-for="[key,label] in fields" :key="key" :title="tokenHint(run.llm[key],run.llm)">
              {{ label }} {{ formatTokens(run.llm[key]) }}
            </span>
          </div>
          <div v-if="run.reranker?.calls">重排序 Token {{ formatTokens(run.reranker.total_tokens) }} · {{ tokenCoverage(run.reranker) }}</div>
          <div v-for="(issue,index) in usageIssues" :key="index" class="issue">{{ issue }}</div>
        </section>
        <p>{{ run.id }} {{ run.error_code }}</p>
        <section v-if="diagnosis">
          <h3>异常诊断 · {{ healthLabels[diagnosis.health_status] }}</h3>
          <p>{{ diagnosis.safe_summary }}</p>
          <p v-for="item in diagnosis.operations" :key="item.sequence">
            第 {{ item.sequence }} 项 · {{ item.action }} · {{ item.status }} {{ item.error_code }}
            <router-link v-if="admin && item.operation_id" :to="{path:'/admin/logs',query:{tab:'correlations',operation_id:item.operation_id}}">操作日志</router-link>
          </p>
          <template v-if="admin">
            <router-link :to="{path:'/admin/logs',query:{tab:'correlations',run_id:run.id}}">关联日志</router-link>　
            <router-link :to="{path:'/agent',state:{diagnosis:{kind:'run',id:run.id}}}">AI 只读诊断</router-link>
          </template>
          <article v-for="issue in [...(diagnosis.failure_steps||[]),...(diagnosis.degraded_steps||[]),...(diagnosis.recovered_steps||[])]" :key="issue.step_id || issue.event_id">
            <b>{{ traceName(issue.stage) }} · {{ issue.diagnostic_code }}</b>
            <p>已确认事实 · {{ issue.confirmed_facts.join(' · ') }}</p>
            <p>可能原因 · {{ issue.possible_causes.join('；') }}</p>
            <p>建议检查 · {{ issue.suggested_checks.join('；') }}</p>
            <el-button v-if="issue.step_id" link type="primary" @click="locate(issue.step_id)">定位步骤</el-button>
          </article>
        </section>
        <p v-if="run.accounting_incomplete">本次运行存在用量记录缺失。</p>
        <p v-if="run.accounting_source==='legacy'">历史记录未采集逐次用量和详细步骤。</p>
        <p v-if="remoteLoading">远程 Trace 加载中…</p>
        <div v-else>Langfuse · {{ remoteState }} {{ remote?.safe_reason }} {{ formatRunTime(remote?.last_updated) }}
          <el-button link type="primary" @click="loadRemote">重新查询</el-button>
        </div>
        <h3>本地执行步骤 <el-button link type="primary" @click="loadLocal">刷新</el-button></h3>
        <p v-if="localError">本地步骤暂不可用，请刷新重试。</p>
        <p v-else-if="localLoading">正在加载本地链路…</p>
        <p v-else-if="!timeline.length">未记录本地步骤或记录已过保留期。</p>
        <div v-if="timing && !localLoading && !localError" class="timing">
          <strong>步骤已覆盖 {{ duration(timing.covered) }} · 未覆盖 {{ duration(timing.uncovered) }}</strong>
          <div>时间条按实际经过时间排列，父步骤包含子步骤，重叠区间只统计一次。</div>
          <div v-if="run.approval_wait_ms">执行耗时已扣除审批等待 {{ duration(run.approval_wait_ms) }}。</div>
          <div v-if="timing.uncovered > 0">未覆盖时间包括步骤之间的间隔和未采集时段。</div>
        </div>
        <details :id="'trace-'+s.id" v-for="s in timeline"  :key="s.id" class="step" :class="{ child:s.parent }">
          <summary>
            <strong><span v-if="s.searchNumber">检索 {{ s.searchNumber }} · </span>{{ stepLabel(s) }} {{ s.tool_name }}</strong>
            <span v-if="retrievalName(s.stage_code)"> · {{ retrievalSummary(s) }}</span>
            <span v-if="s.parallel"> · 并行</span>
            <el-tag size="small" :type="statusTone(s.status)">{{ state(s.status) }}</el-tag>
            {{ duration(s.duration_ms) }} {{ errors[s.error_code] || s.error_code }}
            <span v-if="timing?.bars.has(s.id)" class="track" aria-hidden="true"><i :style="timing.bars.get(s.id)" /></span>
          </summary>
          <p>{{ formatRunTime(s.started_at) }} → {{ formatRunTime(s.finished_at) }} <span v-if="s.parent"> · 上级 {{ s.parent }}（已包含该子步骤耗时）</span></p>
          <dl v-if="s.routing" class="routing-facts">
            <template v-for="(value, key) in s.routing" :key="key">
              <dt>{{ key }}</dt>
              <dd>{{ Array.isArray(value) ? value.join('、') || '无' : typeof value === 'boolean' ? (value ? '是' : '否') : value }}</dd>
            </template>
          </dl>
          <RetrievalStepDetails v-if="retrievalName(s.stage_code)" :step="s" />
          <small v-if="s.remote">已关联 Langfuse</small>
          <div v-if="s.tool_name">鉴权 {{ state(s.authorization_status) }} · 执行 {{ state(s.execution_status) }} · {{ s.result_summary || '未记录摘要' }}
            <router-link v-if="admin && s.tool_call_id" :to="audit(s)">查看工具审计 ↗</router-link>
          </div>
          <div v-for="call in s.attempts" :key="call.id" class="call">
            {{ call.model_name || '未记录模型' }} · 第 {{ call.attempt_no }} 次请求 · {{ state(call.status) }} · {{ duration(call.duration_ms) }}
            <p>{{ source[call.usage_source] }} · {{ coverage({ completeness:call.usage_completeness }) }} {{ errors[call.error_code] || call.error_code }}</p>
            <span v-for="[k,label] in call.model_kind==='llm' ? fields : fields.slice(2)" :key="k" :title="tokenHint(call[k])">{{ label }} Token {{ formatTokens(call[k]) }}　</span>
            <span v-if="call.unit">{{ units[call.unit] }} {{ call.quantity }}</span>
          </div>
        </details>
      </div>
    </el-dialog>
  </main>
</template>

<style scoped>
.monitor { display:grid; gap:var(--panel-gap); min-width:0 }
.monitor > div { min-width:0 }
.stats,.usage { display:grid; grid-template-columns:repeat(auto-fit,minmax(155px,1fr)); gap:12px; margin-bottom:16px }
.stat-card { display:grid; gap:8px; padding:16px; background:var(--el-bg-color); border:1px solid var(--el-border-color-lighter); border-radius:12px }
.stat-card strong,.stat-card a { font-size:21px; font-variant-numeric:tabular-nums }
.usage { grid-template-columns:2fr 1fr }
.usage section { padding:18px }
.numbers,.page-actions { display:flex; gap:16px; flex-wrap:wrap }
.numbers { margin:14px 0; justify-content:space-between }
.numbers strong { display:block; margin-top:6px; font-size:19px; overflow-wrap:anywhere }
.note,small,.stat-card span { color:var(--text-secondary); font-size:13px; line-height:1.7 }
.note { margin:14px 0 }
.detail { overflow-wrap:anywhere; line-height:1.6 }
.step { border-top:1px solid var(--el-border-color-lighter); padding:12px 0 }
.child summary strong { margin-left:20px; font-weight:500 }
.token-summary,.timing { margin:12px 0; padding:12px 16px; border-radius:8px; background:var(--el-fill-color-light) }
.token-values { display:flex; gap:6px 22px; flex-wrap:wrap; margin:4px 0; font-variant-numeric:tabular-nums }
.issue { color:var(--el-color-warning-dark-2) }
.timing div { color:var(--text-secondary); font-size:13px }
.track { display:block; position:relative; height:5px; margin-top:8px; background:var(--el-fill-color); border-radius:4px; overflow:hidden }
.track i { position:absolute; height:100%; min-width:2px; background:var(--el-color-primary); border-radius:4px }
.child .track i { background:var(--el-color-primary-light-3) }
summary { cursor:pointer }
.step .el-tag { margin:0 12px }
.call { background:var(--el-fill-color-light); border-radius:8px; margin:8px 0; padding:12px }
a { color:var(--el-color-primary) }
@media(max-width:760px) { .usage { grid-template-columns:1fr } .stats { grid-template-columns:1fr 1fr } }
.routing-facts { display: grid; grid-template-columns: max-content minmax(0, 1fr); gap: 5px 12px; font-size: 13px; }
.routing-facts dt { font-weight: 600; }
.routing-facts dd { margin: 0; overflow-wrap: anywhere; }
</style>
