<script setup>
import { computed, ref, watch } from 'vue'
import { useRouter,useRoute } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'
import api from '../../api/client'
import { copyText } from '../../utils/clipboard'
const router=useRouter(), route=useRoute()
const tabs={overview:'日志总览',events:'日志检索',incidents:'异常管理',correlations:'关联事件',alerts:'告警记录','alert-rules':'告警规则'}
const root='/admin/logs/'
const tab=ref('overview'), params=ref({}), result=ref({}), selected=ref(), open=ref(false), loading=ref(false), failed=ref(false)
const hours=ref(24), range=ref([]), page=ref(1), form=ref({}), saving=ref(false)
const ids=['run_id','operation_id','correlation_id','http_request_id','trace_id','tool_call_id','resource_id','incident_id','job_uid','pod_uid','conversation_id','step_id','provider_request_id','observation_id']
const labels={evaluation_state:'检测状态',evaluated_at:'最近检测',healthy_streak:'连续健康次数',fired_value:'触发值',fired_evidence:'触发证据',source_at:'采样时间',module:'模块',error_code:'错误码',event_code:'事件代码',keyword:'关键词',actor_user_id:'发起人 ID',target_user_id:'目标用户 ID',namespace:'命名空间',level:'等级',status:'状态',stage_code:'阶段',fingerprint:'异常指纹',dependency:'依赖',duration_ms:'耗时 (ms)',exception_type:'异常类型',http_status:'HTTP 状态',occurred_at:'发生时间',created_at:'记录时间',outcome:'结果',message:'事件摘要',first_at:'首次发生',last_at:'最近发生',count:'累计次数',affected_users:'影响用户',scope_key:'检测对象',rule_id:'规则',value:'检测值',threshold:'阈值',recovered_at:'恢复时间',name:'名称',enabled:'启用',window_minutes:'窗口（分钟）',consecutive:'连续次数',min_samples:'最小样本',state:'检测状态',checked_at:'检测时间',streak:'连续异常',note:'处理备注',evidence:'证据',after:'处理结果',before:'原状态',route:'路由',method:'请求方法',tool:'工具',model_kind:'模型类型',attempt:'尝试次数',reason:'原因'}
const states={stale:'检测未更新',disabled:'已停用',checked:'已检测',unavailable:'不可用',pending:'待处理',processing:'处理中',ignored:'已忽略',resolved:'已解决',firing:'告警中',recovered:'已恢复',healthy:'正常',unknown:'未知',insufficient_data:'样本不足',abnormal:'异常',succeeded:'成功',failed:'失败',warning:'降级',denied:'拒绝'}
const rules=computed(()=>tab.value==='alert-rules')
const notices=computed(()=>tab.value==='alerts'&&route.query.notices==='1')
Object.assign(labels,{read:'已读',resource_id:'资源 ID',resource_type:'资源类型'})
const columns=computed(()=>notices.value?['created_at','message','read']:({
  incidents:['last_at','module','error_code','count','status'],
  alerts:['created_at','rule_id','scope_key','level','status','evaluation_state','fired_value','threshold'],
  'alert-rules':['name','enabled','level','evaluation_state','evaluated_at','threshold','window_minutes','consecutive']
})[tab.value]||['occurred_at','level','module','actor_user_id','message','error_code','resource_id','duration_ms'])
const rows=computed(()=>result.value.items||result.value.latest||[])
const cards=computed(()=>({'关键事件':result.value.total,'警告':result.value.levels?.WARNING??0,'错误':result.value.levels?.ERROR??0,'严重错误':result.value.levels?.CRITICAL??0,'当前待处理异常':result.value.incidents,'当前告警':result.value.firing}))
function format(v){
  if(typeof v==='boolean') return v?'是':'否'
  if(typeof v==='string'&&/^\d{4}-\d\d-\d\dT/.test(v))return new Date(v.endsWith('Z')?v:v+'Z').toLocaleString()
  return Object.hasOwn(states,v)?states[v]:v??'未记录'
}
const fields=obj=>Object.entries(obj||{}).filter(([,v])=>v!=null&&typeof v!=='object')
const editable=computed(()=>{
  const k=selected.value?.id
  return [...(['agent','reranker','disk'].includes(k)?['threshold']:[]),
    ...(['agent','reranker','disk','pod','llm'].includes(k)?['window_minutes']:[]),
    ...(['agent','reranker'].includes(k)?['min_samples']:[]),
    ...(!['agent','reranker','disk','pod','compensation'].includes(k)?['consecutive']:[])]
})
let version=0, detailVersion=0
async function load(p=1){
  const seq=++version
  page.value=p; loading.value=true;failed.value=false
  const q=Object.fromEntries(fields(params.value).filter(([,v])=>v!==''))
  if(q.time_from&&q.time_to)q.hours=undefined
  else if(hours.value===-1){q.time_from=new Date(Date.now()-900000).toISOString();q.time_to=new Date().toISOString()}
  else if(hours.value===0&&range.value?.length){q.time_from=range.value[0].toISOString();q.time_to=range.value[1].toISOString()}
  else q.hours=hours.value||24
  try{const {data}=await api.get(root+(notices.value?'notifications':tab.value),{params:{...q,page:p}})
    if(seq===version)result.value=data
  }catch{if(seq===version){result.value={};failed.value=true}}
  finally{if(seq===version)loading.value=false}
}
function card(k){
  const windowFilter={time_from:result.value.time_from,time_to:result.value.time_to}
  if(k==='当前告警')return go('alerts',{status:'firing'})
  if(k==='当前待处理异常')return go('incidents',{status:'pending'})
  const level=({'警告':'WARNING','错误':'ERROR','严重错误':'CRITICAL'})[k]
  go('events',level?{level,...windowFilter}:windowFilter)
}
function go(name,query={}){router.push({path:'/admin/logs',query:{tab:name,...query}})}
watch(()=>route.fullPath,()=>{
  detailVersion++;open.value=false
  const {tab:name,...query}=route.query
  tab.value=Object.hasOwn(tabs,name)?name:'overview'
  params.value=query;result.value={}
  if(tab.value!=='correlations'||ids.some(k=>query[k]))load()
  else {version++;loading.value=false;failed.value=false}
},{immediate:true})
async function markRead(row){
  try{
    await api.post(root+'notifications/'+(row?row.id+'/read':'read-all'),null,{params:row?{}:{until:result.value.watermark}})
    window.dispatchEvent(new Event('system-notices-read'))
    if(row)go('alerts',{alert_id:row.alert_id})
    else load()
  }catch{ElMessage.error('标记已读失败')}
}
async function show(row){
  if(notices.value)return markRead(row)
  const seq=++detailVersion
  const path=['overview','correlations'].includes(tab.value)?'events':tab.value
  try{
    const value=rules.value?row:(await api.get(root+path+'/'+encodeURIComponent(row.id))).data
    if(seq!==detailVersion)return
    copiedKey.value='';selected.value=value;open.value=true
    form.value=rules.value?{enabled:value.enabled,level:value.level,...Object.fromEntries(editable.value.map(k=>[k,value[k]]))}:{status:value.status,note:''}
  }catch{ElMessage.error('详情不可用或记录已过期')}
}
async function save(){
  if(rules.value){
    if(editable.value.some(k=>!Number.isFinite(form.value[k])))return ElMessage.warning('请补全规则参数')
    try{await ElMessageBox.confirm('保存后按新规则重新评估，已有告警保留原触发条件。','确认保存规则')}catch{return}
  }
  saving.value=true
  try{await api.patch(root+tab.value+'/'+selected.value.id,{...form.value,expected_version:selected.value.version})
    open.value=false;ElMessage.success('已保存');load(page.value)
  }catch(e){ElMessage.error(e.response?.status===409?'记录已更新，请重新打开':'保存失败，请检查输入');load(page.value)}
  finally{saving.value=false}
}
function diagnose(){
  const key=tab.value==='incidents'?'incident_id':'event_id'
  router.push({path:'/agent',query:{diagnose:key+'='+(selected.value.event_id||selected.value.id)}})
}

/* ---------- Detail drawer presentation ---------- */
const copiedKey=ref('')
let copyTimer
async function copyValue(key,value){
  const text=String(format(value))
  try{
    await copyText(text)
    copiedKey.value=key
    clearTimeout(copyTimer)
    copyTimer=setTimeout(()=>{copiedKey.value=''},1800)
  }catch{ElMessage.error('复制失败')}
}
const traceKeys=new Set(['id','cause_event_id','event_id','alert_id','active_key',...ids])
const requestKeys=new Set(['route','method','http_status','duration_ms','tool','model_kind','attempt','reason','namespace','resource_type','dependency','actor_user_id','target_user_id'])
function levelTone(v){
  return ({INFO:'info',DEBUG:'info',WARNING:'warning',WARN:'warning',ERROR:'danger',CRITICAL:'danger'})[String(v).toUpperCase()]||'info'
}
function stateTone(v){
  const s=String(v)
  if(['succeeded','success','resolved','recovered','healthy','正常','已解决','已恢复','是'].includes(s))return 'success'
  if(['failed','failure','error','firing','abnormal','denied','异常','失败','告警中','拒绝'].includes(s))return 'danger'
  if(['warning','degraded','pending','processing','ignored','stale','insufficient_data','降级','待处理','处理中','已忽略','否'].includes(s))return 'warning'
  return 'info'
}
function httpTone(v){
  const n=Number(v)
  if(n>=200&&n<300)return 'success'
  if(n>=300&&n<400)return 'primary'
  if(n>=400&&n<500)return 'warning'
  if(n>=500)return 'danger'
  return 'info'
}
function badgeTone(k,v){
  if(k==='level')return levelTone(v)
  if(k==='http_status')return httpTone(v)
  if(['outcome','status','state','evaluation_state','enabled','read'].includes(k))return stateTone(v)
  return ''
}
function isIdKey(k){return traceKeys.has(k)||/(?:_id|^id$|_uid|_key)$/.test(k)}
function isMono(k,v){
  return isIdKey(k)||k==='route'||k==='method'||k==='error_code'||k==='exception_type'
    ||(typeof v==='string'&&/^[0-9a-f-]{32,}$/i.test(v))
}
function copyable(k,v){
  return v!=null&&v!==''&&(isIdKey(k)||(typeof v==='string'&&v.length>=24))
}
const headerCode=computed(()=>{
  const s=selected.value
  if(!s)return ''
  return s.event_code||s.name||s.rule_id||s.module||''
})
const headerSummary=computed(()=>{
  const s=selected.value
  if(!s)return ''
  return s.message||s.scope_key||s.fingerprint||''
})
const metricCards=computed(()=>{
  const s=selected.value
  if(!s)return []
  const cards=[]
  const timeKey=['occurred_at','created_at','last_at','checked_at','evaluated_at'].find(k=>s[k]!=null)
  if(timeKey)cards.push({key:timeKey,label:labels[timeKey]||'时间',value:format(s[timeKey]).replace(' ','\n'),tone:'',mono:true})
  for(const k of ['level','outcome','status','http_status','duration_ms']){
    if(s[k]==null)continue
    cards.push({
      key:k,
      label:labels[k]||k,
      value:k==='duration_ms'?`${s[k]} ms`:format(s[k]),
      tone:badgeTone(k,s[k]),
      mono:k==='duration_ms'||k==='http_status'
    })
  }
  return cards
})
const metricKeySet=computed(()=>new Set(metricCards.value.map(c=>c.key)))
const detailGroups=computed(()=>{
  const s=selected.value
  if(!s)return []
  const top=fields(s)
  const attrs=fields(s.attributes)
  const seen=new Set(top.map(([k])=>k))
  const basic=[],request=[],trace=[],extra=[]
  const row=(k,v)=>({key:k,label:labels[k]||k,value:format(v),raw:v})
  for(const [k,v] of top){
    if(metricKeySet.value.has(k))continue
    const target=traceKeys.has(k)?trace:requestKeys.has(k)?request:basic
    target.push(row(k,v))
  }
  for(const [k,v] of attrs){
    if(seen.has(k))continue
    ;(requestKeys.has(k)?request:extra).push(row(k,v))
  }
  return [
    {title:'基本信息',rows:basic},
    {title:'请求 / 路由信息',rows:request},
    {title:'追踪标识',rows:trace},
    {title:'扩展字段',rows:extra}
  ].filter(g=>g.rows.length)
})
</script>
<template>
<main class="logs">
  <h1>日志中心</h1>
  <el-tabs :model-value="tab" @tab-change="name=>go(name)"><el-tab-pane v-for="(text,name) in tabs" :key="name" :name="name" :label="text"/></el-tabs>
  <el-card shadow="never">
    <el-radio-group v-if="tab==='alerts'" :model-value="notices?'notice':'record'" @change="v=>go('alerts',v==='notice'?{notices:'1'}:{})">
      <el-radio-button value="record">告警记录</el-radio-button>
      <el-radio-button value="notice">站内通知</el-radio-button>
    </el-radio-group>
    <div class="filters">
      <template v-if="notices">
        <el-select v-model="params.read" placeholder="全部通知" clearable @change="load()">
          <el-option label="未读" :value="false"/><el-option label="已读" :value="true"/>
        </el-select>
        <el-button v-if="result.unread" @click="markRead()">全部已读</el-button>
      </template>
      <template v-if="['overview','events','correlations'].includes(tab)">
        <el-select v-model="hours" aria-label="时间窗口" @change="delete params.time_from; delete params.time_to" ><el-option v-for="[h,t] in [[-1,'近 15 分钟'],[1,'近 1 小时'],[24,'近 24 小时'],[168,'近 7 天'],[0,'自定义']]" :key="h" :value="h" :label="t"/></el-select>
        <el-date-picker v-if="!hours" v-model="range" type="datetimerange"/>
        <el-input v-for="k in ['module','level','error_code','keyword']" :key="k" v-model="params[k]" :placeholder="labels[k]" clearable/>
      </template>
      <el-select v-if="!notices&&['alerts','incidents'].includes(tab)" v-model="params.status" placeholder="全部状态" clearable>
        <el-option v-for="k in tab==='alerts'?['firing','recovered']:['pending','processing','resolved','ignored']" :key="k" :value="k" :label="states[k]"/>
      </el-select>
      <template v-if="tab==='incidents'">
        <el-input v-for="k in ['fingerprint','error_code','module']" :key="k" v-model="params[k]" :placeholder="labels[k]" clearable/>
      </template>
      <el-button type="primary" @click="load()">查询 / 刷新</el-button>
      <el-button @click="params={};hours=24;range=[];load()">清空</el-button>
    </div>
    <details v-if="['events','correlations'].includes(tab)" :open="tab==='correlations'"><summary>高级筛选 · 精确业务标识</summary>
      <div class="filters"><el-input v-for="k in [...ids,'actor_user_id','target_user_id','namespace','resource_type','dependency','event_code','stage_code','outcome']" :key="k" v-model="params[k]" :placeholder="labels[k]||k" clearable/></div>
    </details>
    <el-alert v-if="failed" type="error" title="查询失败，请检查时间范围、关联标识和服务状态"/>
    <section v-loading="loading">
      <template v-if="tab==='overview'&&result.levels">
        <div class="cards"><button v-for="(v,k) in cards" :key="k" @click="card(k)">{{ k }}<strong>{{ v }}</strong></button></div>
        <p>当前后端进程 · 排队 {{ result.queue_depth }} · 未入库 {{ result.dropped }} · 最近写入 {{ format(result.last_write) }}</p>
        <h3>模块分布</h3><el-button v-for="(v,k) in result.modules" :key="k" link @click="go('events',{module:k})">{{ k }} · {{ v }}</el-button>
        <p>当前待处理异常与当前告警不受所选时间范围限制。</p>
        <h3>高频错误 · 前 10 项</h3>
        <el-table :data="result.top_errors" empty-text="该时段没有错误" @row-click="r=>go('events',{error_code:r.error_code,time_from:result.time_from,time_to:result.time_to})">
          <el-table-column prop="error_code" label="错误码"/><el-table-column prop="count" label="错误事件数"/>
        </el-table>
        <h3>当前告警</h3>
        <el-table :data="result.active" empty-text="当前没有活动告警" @row-click="r=>go('alerts',{alert_id:r.id})">
          <el-table-column prop="rule_id" label="规则"/><el-table-column prop="scope_key" label="检测对象"/>
          <el-table-column label="最近检测"><template #default="{row}">{{ format(row.last_at) }}</template></el-table-column>
        </el-table>
        <h3>最近错误</h3>
      </template>
      <el-table :data="rows" empty-text="暂无记录">
        <el-table-column v-for="k in columns" :key="k" :label="labels[k]" :min-width="k.endsWith('_at')?175:130" show-overflow-tooltip>
          <template #default="{row}">{{ format(row[k]) }}</template>
        </el-table-column>
        <el-table-column fixed="right" width="88"><template #default="{row}"><el-button link type="primary" @click="show(row)">{{ notices?'查看告警':'详情' }}</el-button></template></el-table-column>
      </el-table>
      <el-pagination v-if="!rules&&tab!=='overview'" :current-page="page" :total="result.total||0" :page-size="20" layout="prev,pager,next,total" @current-change="load"/>
    </section>
  </el-card>
  <el-drawer v-model="open" size="min(620px,100vw)" class="log-detail-drawer" :show-close="false">
    <template #header>
      <div class="log-detail-header">
        <div class="log-detail-header__icon" :class="`is-${levelTone(selected?.level)}`" aria-hidden="true">
          <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round"><path d="M8 4h8l4 4v12H4V4z"/><path d="M15 4v5h5 M8 13h8 M8 17h5"/></svg>
        </div>
        <div class="log-detail-header__text">
          <div class="log-detail-header__title">
            <strong>记录详情</strong>
            <span v-if="headerCode" class="log-detail-header__code" :title="headerCode">{{ headerCode }}</span>
          </div>
          <div v-if="headerSummary" class="log-detail-header__summary" :title="headerSummary">{{ headerSummary }}</div>
        </div>
        <button type="button" class="log-detail-header__close" aria-label="关闭" @click="open=false">
          <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round"><path d="M6 6l12 12 M18 6 6 18"/></svg>
        </button>
      </div>
    </template>
    <div v-if="selected" class="log-detail-body">
      <div v-if="metricCards.length" class="detail-metrics">
        <div v-for="m in metricCards" :key="m.key" class="metric-card" :class="[`is-${m.tone||'neutral'}`,{'is-strong':m.key==='duration_ms'||m.key==='http_status'}]">
          <span class="metric-card__label">{{ m.label }}</span>
          <span v-if="m.tone" class="detail-badge" :class="`is-${m.tone}`">{{ m.value }}</span>
          <strong v-else class="metric-card__value" :class="{'is-mono':m.mono}" :title="m.value.replace('\n',' ')">{{ m.value }}</strong>
        </div>
      </div>

      <section v-for="group in detailGroups" :key="group.title" class="detail-section">
        <div class="detail-section__head"><h3>{{ group.title }}</h3><span>{{ group.rows.length }}</span></div>
        <dl class="detail-rows">
          <div v-for="row in group.rows" :key="row.key" class="detail-row">
            <dt>
              <span class="detail-row__label">{{ row.label }}</span>
              <span v-if="labels[row.key]&&labels[row.key]!==row.key" class="detail-row__key">{{ row.key }}</span>
            </dt>
            <dd>
              <span v-if="badgeTone(row.key,row.raw)" class="detail-badge" :class="`is-${badgeTone(row.key,row.raw)}`">{{ row.value }}</span>
              <span v-else class="detail-value" :class="{'is-mono':isMono(row.key,row.raw),'is-id':isIdKey(row.key)}" :title="row.value">{{ row.value }}</span>
              <button v-if="copyable(row.key,row.raw)" type="button" class="copy-btn" :class="{'is-copied':copiedKey===row.key}" :title="copiedKey===row.key?'已复制':'复制'" :aria-label="`复制 ${row.label}`" @click="copyValue(row.key,row.raw)">
                <svg v-if="copiedKey===row.key" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="m5 13 4 4L19 7"/></svg>
                <svg v-else viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><rect x="9" y="9" width="11" height="11" rx="2"/><path d="M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1"/></svg>
                <span v-if="copiedKey===row.key">已复制</span>
              </button>
            </dd>
          </div>
        </dl>
      </section>

      <section v-if="selected.diagnostic" class="detail-section">
        <div class="detail-section__head"><h3>诊断信息</h3></div>
        <div class="detail-card">
          <div v-if="selected.diagnostic.safe_summary"><h4>已确认事实</h4><p>{{ selected.diagnostic.safe_summary }}</p></div>
          <div v-if="selected.diagnostic.possible_causes?.length"><h4>可能原因</h4><p>{{ selected.diagnostic.possible_causes.join('；') }}</p></div>
          <div v-if="selected.diagnostic.suggested_checks?.length"><h4>建议检查</h4><p>{{ selected.diagnostic.suggested_checks.join('；') }}</p></div>
        </div>
      </section>

      <div class="detail-actions">
        <el-button v-if="!rules&&(tab!=='alerts'||selected.event_id)" type="primary" plain @click="diagnose">AI 只读诊断</el-button>
        <el-button v-if="selected.run_id" @click="$router.push({path:'/admin/agent',query:{run_id:selected.run_id}})">助手链路</el-button>
        <el-button v-for="k in ids.filter(k=>selected[k])" :key="k" link @click="go('correlations',{[k]:selected[k]})">关联 {{ k }}</el-button>
      </div>

      <div v-if="rules" class="detail-section">
        <div class="detail-section__head"><h3>规则参数</h3></div>
        <div class="detail-card">
          <div class="detail-form-row"><span>启用</span><el-switch v-model="form.enabled" active-text="启用"/></div>
          <div class="detail-form-row"><span>等级</span><el-select v-model="form.level"><el-option label="警告" value="WARNING"/><el-option label="严重" value="CRITICAL"/></el-select></div>
          <div v-for="k in editable" :key="k" class="detail-form-row"><span>{{ labels[k] }}</span><el-input-number v-model="form[k]" :min="1" :max="k==='window_minutes'?1440:k==='min_samples'?10000:100" :precision="k==='threshold'?2:0"/></div>
        </div>
        <div class="detail-actions"><el-button type="primary" :loading="saving" @click="save">保存规则</el-button></div>
      </div>

      <template v-if="tab==='incidents'">
        <section class="detail-section">
          <div class="detail-section__head"><h3>最近事件</h3></div>
          <div class="detail-card">
            <p v-for="e in selected.events" :key="e.id" class="detail-line">{{ format(e.occurred_at) }} · {{ e.message }} · <span class="is-mono">{{ e.id }}</span></p>
            <p v-if="!selected.events?.length" class="detail-line muted">关联记录已过期或不可用</p>
          </div>
        </section>
        <section class="detail-section">
          <div class="detail-section__head"><h3>处理记录</h3></div>
          <div class="detail-card">
            <p v-for="a in selected.actions" :key="a.id" class="detail-line">{{ format(a.created_at) }} · 管理员 {{ a.actor_user_id }} · {{ format(a.after) }} {{ a.note }}</p>
          </div>
          <div v-if="selected.status!=='resolved'" class="detail-card detail-form-stack">
            <el-select v-model="form.status"><el-option v-for="s in ['pending','processing','resolved','ignored']" :key="s" :value="s" :label="states[s]"/></el-select>
            <el-input v-model="form.note" maxlength="256" placeholder="处理备注，请勿填写敏感信息"/>
            <el-button type="primary" :loading="saving" @click="save">提交处理</el-button>
          </div>
          <div class="detail-actions"><el-button link @click="go('events',{incident_id:selected.id})">查看关联事件</el-button></div>
        </section>
      </template>

      <section v-if="selected.rule_snapshot" class="detail-section">
        <div class="detail-section__head"><h3>触发时的规则</h3></div>
        <dl class="detail-rows">
          <div v-for="[k,v] in fields(selected.rule_snapshot)" :key="k" class="detail-row">
            <dt><span class="detail-row__label">{{ labels[k]||k }}</span><span v-if="labels[k]&&labels[k]!==k" class="detail-row__key">{{ k }}</span></dt>
            <dd><span class="detail-value">{{ v }}</span></dd>
          </div>
        </dl>
      </section>

      <section v-if="(selected.checks||(selected.check?[selected.check]:[])).length" class="detail-section">
        <div class="detail-section__head"><h3>检测明细</h3></div>
        <div class="detail-card">
          <p v-for="c in selected.checks||[selected.check]" :key="c.id" class="detail-line">{{ c.scope_key }} · {{ format(c.state) }} · {{ format(c.checked_at) }} · {{ format(c.value) }}</p>
        </div>
      </section>
    </div>
  </el-drawer>
</main>
</template>
<style scoped>
.logs{max-width:1500px;margin:auto;overflow-wrap:anywhere}.filters,.cards{display:flex;flex-wrap:wrap;gap:12px;margin:14px 0}.filters>:is(.el-select,.el-input){width:160px}.cards>button{cursor:pointer;border:none;border-radius:10px;flex:1;min-width:110px;padding:16px;color:var(--el-text-color-secondary);background:var(--el-fill-color-light);border-radius:10px}.cards strong{display:block;font-size:25px;color:var(--el-text-color-primary);margin-top:8px}summary{cursor:pointer}.logs>section{min-height:180px}p{line-height:1.6;font-size:14px}

/* ---------- Record detail drawer ---------- */
.log-detail-drawer :deep(.el-drawer__header) {
  position: relative;
  margin-bottom: 0;
  padding: 18px 22px;
  background: linear-gradient(180deg, #fbfaff, var(--surface));
}
.log-detail-drawer :deep(.el-drawer__header)::before {
  content: '';
  position: absolute;
  inset: 0 0 auto;
  height: 3px;
  background: linear-gradient(90deg, var(--primary), var(--accent));
}
.log-detail-drawer :deep(.el-drawer__body) { padding: 0; scrollbar-width: thin; scrollbar-color: #d5daec transparent; }
.log-detail-header { display: flex; align-items: center; gap: 13px; min-width: 0; padding-right: 38px; }
.log-detail-header__icon {
  width: 40px; height: 40px; flex: none; display: grid; place-items: center;
  border-radius: var(--radius-md); color: var(--info); background: var(--info-soft);
}
.log-detail-header__icon svg { width: 20px; height: 20px; }
.log-detail-header__icon.is-success { color: var(--success); background: var(--success-soft); }
.log-detail-header__icon.is-warning { color: var(--warning); background: var(--warning-soft); }
.log-detail-header__icon.is-danger { color: var(--danger); background: var(--danger-soft); }
.log-detail-header__icon.is-primary { color: var(--primary); background: var(--primary-soft); }
.log-detail-header__text { min-width: 0; flex: 1; }
.log-detail-header__title { display: flex; align-items: center; gap: 9px; flex-wrap: wrap; }
.log-detail-header__title strong { font-family: var(--font-display); font-size: 19px; font-weight: 700; letter-spacing: -.02em; color: var(--text-primary); }
.log-detail-header__code { font-family: var(--font-mono); font-size: 11.5px; font-weight: 600; color: var(--primary); background: var(--primary-soft); padding: 2px 8px; border-radius: 6px; max-width: 100%; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.log-detail-header__summary { margin-top: 4px; font-size: 12.5px; color: var(--text-secondary); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.log-detail-header__close {
  position: absolute; top: 50%; right: 16px; transform: translateY(-50%);
  width: 32px; height: 32px; display: grid; place-items: center; cursor: pointer;
  border: none; border-radius: var(--radius-sm); background: transparent; color: var(--text-secondary);
  transition: background-color .16s ease, color .16s ease;
}
.log-detail-header__close svg { width: 17px; height: 17px; }
.log-detail-header__close:hover { background: var(--primary-soft); color: var(--primary); }
.log-detail-body { padding: 20px 22px 32px; }
.detail-metrics {
  display: flex; flex-wrap: wrap; gap: 10px;
  padding: 14px; border: 1px solid var(--border); border-radius: var(--panel-radius);
  background: linear-gradient(135deg, #f8f7ff 0%, #f3fbfa 100%);
}
.metric-card {
  position: relative; flex: 1 1 0; min-width: 0; padding: 11px 12px;
  background: var(--surface); border: 1px solid var(--border); border-radius: var(--radius-md);
  display: flex; flex-direction: column; align-items: flex-start; gap: 6px;
}
.metric-card:first-child { flex: 2 1 0; }
.metric-card::before {
  content: ''; position: absolute; inset: 0 0 auto; height: 2px; border-radius: var(--radius-md) var(--radius-md) 0 0;
  background: var(--info); opacity: .65;
}
.metric-card.is-success::before { background: var(--success); }
.metric-card.is-warning::before { background: var(--warning); }
.metric-card.is-danger::before { background: var(--danger); }
.metric-card.is-primary::before { background: var(--primary); }
.metric-card__label { font-size: 11.5px; font-weight: 600; color: var(--text-secondary); white-space: nowrap; }
.metric-card__value { font-family: var(--font-display); font-size: 15px; font-weight: 700; color: var(--text-primary); letter-spacing: -.02em; overflow-wrap: anywhere; white-space: pre-line; line-height: 1.35; }
.metric-card__value.is-mono { font-family: var(--font-mono); font-size: 13.5px; font-variant-numeric: tabular-nums; }
.detail-badge {
  display: inline-flex; align-items: center; max-width: 100%; padding: 3px 9px;
  border-radius: 6px; font-size: 12px; font-weight: 700; line-height: 1.35;
  font-family: var(--font-mono); letter-spacing: .015em; overflow-wrap: anywhere;
  background: var(--info-soft); color: var(--info);
}
.detail-badge.is-success { background: var(--success-soft); color: var(--success); }
.detail-badge.is-warning { background: var(--warning-soft); color: var(--warning); }
.detail-badge.is-danger { background: var(--danger-soft); color: var(--danger); }
.detail-badge.is-primary { background: var(--primary-soft); color: var(--primary); }
.detail-section { margin-top: 22px; }
.detail-section__head { display: flex; align-items: center; gap: 9px; margin-bottom: 10px; }
.detail-section__head::before { content: ''; width: 3px; height: 14px; border-radius: 2px; background: linear-gradient(180deg, var(--primary), var(--accent)); }
.detail-section__head h3 { margin: 0; font-family: var(--font-display); font-size: 14.5px; font-weight: 700; color: var(--text-primary); letter-spacing: -.015em; }
.detail-section__head span { font-family: var(--font-mono); font-size: 11px; color: var(--text-disabled); }
.detail-rows { margin: 0; border: 1px solid var(--border); border-radius: var(--radius-md); overflow: hidden; background: var(--surface); }
.detail-row {
  display: grid; grid-template-columns: minmax(126px, 32%) minmax(0, 1fr); gap: 12px;
  padding: 10px 14px; border-bottom: 1px solid var(--border); align-items: start;
  transition: background-color .14s ease;
}
.detail-row:last-child { border-bottom: none; }
.detail-row:nth-child(even) { background: #fafbff; }
.detail-row:hover { background: #f5f3ff; }
.detail-row dt { display: flex; flex-direction: column; gap: 2px; min-width: 0; }
.detail-row__label { font-size: 12.5px; font-weight: 600; color: var(--text-secondary); }
.detail-row__key { font-family: var(--font-mono); font-size: 10.5px; color: var(--text-disabled); overflow-wrap: anywhere; }
.detail-row dd { margin: 0; display: flex; align-items: center; justify-content: space-between; gap: 8px; min-width: 0; }
.detail-value { min-width: 0; font-size: 13.5px; color: var(--text-primary); line-height: 1.6; overflow-wrap: anywhere; }
.detail-value.is-mono { font-family: var(--font-mono); font-size: 12.5px; }
.detail-value.is-id {
  display: inline-block; max-width: 100%; padding: 3px 8px;
  background: var(--surface-muted); border: 1px solid var(--border);
  border-radius: 6px; word-break: break-all; color: #333f6b;
}
.copy-btn {
  flex: none; width: 28px; height: 28px; display: inline-grid; place-items: center; gap: 3px;
  cursor: pointer; border: 1px solid transparent; border-radius: 7px;
  background: transparent; color: var(--text-disabled);
  transition: background-color .14s ease, color .14s ease, border-color .14s ease;
}
.copy-btn svg { width: 14px; height: 14px; }
.copy-btn:hover { background: var(--primary-soft); color: var(--primary); border-color: #dcd7ff; }
.copy-btn.is-copied { width: auto; padding: 0 8px; display: inline-flex; background: var(--success-soft); color: var(--success); font-size: 11.5px; font-weight: 600; }
.copy-btn span { white-space: nowrap; }
.detail-card {
  padding: 14px 16px; border: 1px solid var(--border); border-radius: var(--radius-md);
  background: var(--surface-muted); display: flex; flex-direction: column; gap: 10px;
}
.detail-card h4 { margin: 0 0 4px; font-size: 12.5px; font-weight: 700; color: var(--text-primary); }
.detail-card p { margin: 0; font-size: 13px; color: var(--text-secondary); }
.detail-line { overflow-wrap: anywhere; }
.detail-line .is-mono { font-family: var(--font-mono); font-size: 12px; }
.detail-actions { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; margin-top: 18px; padding-top: 16px; border-top: 1px solid var(--border); }
.detail-form-row { display: grid; grid-template-columns: minmax(88px, 120px) minmax(0, 1fr); align-items: center; gap: 12px; font-size: 13px; font-weight: 600; color: var(--text-secondary); }
.detail-form-stack .el-select, .detail-form-stack .el-input { width: 100%; }
@media (max-width: 560px) {
  .log-detail-drawer :deep(.el-drawer__header) { padding: 15px 16px; }
  .log-detail-body { padding: 16px 16px 28px; }
  .detail-metrics { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); padding: 10px; }
  .metric-card:first-child { grid-column: span 2; }
  .detail-row { grid-template-columns: 1fr; gap: 4px; padding: 9px 12px; }
  .detail-row dt { flex-direction: row; align-items: baseline; flex-wrap: wrap; gap: 6px; }
  .detail-form-row { grid-template-columns: 1fr; gap: 6px; }
}
</style>
