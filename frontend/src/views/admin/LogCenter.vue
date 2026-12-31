<script setup>
import {computed,ref,watch} from 'vue'
import {useRoute,useRouter} from 'vue-router'
import {ElMessage,ElMessageBox} from 'element-plus'
import api from '../../api/client'
import LogEvent from './LogEvent.vue'
import LogEvidence from './LogEvidence.vue'
import {ids,time,state,tone,elapsed,span,metric} from './logDisplay'
const tabs={overview:'日志总览',events:'日志检索',incidents:'异常管理',correlations:'关联事件',alerts:'告警记录','alert-rules':'告警规则'}
const modules={logs:'日志中心',agent:'AI 助手',tool:'工具调用',approval:'审批',model:'模型服务',rag:'知识检索',knowledge:'知识库',index:'索引',embedding:'向量化',ingestion:'文档入库',auth:'认证与用户',instance:'实例',platform:'平台运维',monitoring:'资源监控',system:'系统运行',alerts:'告警',jobs:'任务',build:'镜像构建',registry:'镜像仓库',observability:'助手监控',quota:'资源配额',admin:'管理后台'}
const outcomes={succeeded:'成功',failed:'失败',degraded:'降级',denied:'拒绝',partial:'部分完成',recovered:'已恢复',submitted:'已提交',warning:'警告'}
const levels=['INFO','WARNING','ERROR','CRITICAL','DEBUG']
const statuses=['pending','processing','resolved','ignored']
const periods=[[.25,'近 15 分钟'],[1,'近 1 小时'],[24,'近 24 小时'],[168,'近 7 天'],[0,'自定义']]
const router=useRouter(),route=useRoute(),root='/admin/logs/'
const tab=ref('overview'),params=ref({}),period=ref(24),range=ref([]),page=ref(1),result=ref({}),busy=ref(false),error=ref('')
const selected=ref(),open=ref(false),kind=ref(''),form=ref({}),saving=ref(false),cluster=ref({})
const notices=computed(()=>tab.value==='alerts'&&route.query.notices==='1')
const rules=computed(()=>tab.value==='alert-rules')
const rows=computed(()=>result.value.items||[])
const cards=computed(()=>{
 const r=result.value,w={time_from:r.time_from,time_to:r.time_to}
 return [['业务事件',r.business_count,'events',{category:'business',...w}],['错误事件',r.levels?.ERROR||0,'events',{level:'ERROR',...w}],['严重错误',r.levels?.CRITICAL||0,'events',{level:'CRITICAL',...w}],['待处理异常',r.incidents,'incidents',{status:'pending'}],['处理中异常',r.processing,'incidents',{status:'processing'}],['当前告警',r.firing,'alerts',{status:'firing'}]]
})
const options={threshold:'阈值（%）',window_minutes:'窗口或持续时间（分钟）',min_samples:'最小样本数（次）',consecutive:'连续失败次数（次）'}
const editable=computed(()=>{
 const k=selected.value?.id
 return [...(['agent','reranker','disk'].includes(k)?['threshold']:[]),...(['agent','reranker','disk','pod','llm'].includes(k)?['window_minutes']:[]),...(['agent','reranker'].includes(k)?['min_samples']:[]),...(!['agent','reranker','disk','pod','compensation'].includes(k)?['consecutive']:[])]
})
const summary=r=>r.checks.length===1?metric(r.checks[0].measurement):Object.entries(r.distribution).map(([k,n])=>state(k)+' '+n).join(' · ')||'—'
let version=0,request=0
function go(name,query={}){router.push({path:'/admin/logs',query:{tab:name,...query}})}
function link(k,v){go('correlations',{[k]:v})}
function reset(){
 params.value={};period.value=24;range.value=[];page.value=1;result.value={};error.value='';busy.value=false;version++
 if(tab.value!=='correlations')load()
}
async function load(p=1){
 const seq=++version
 const q=Object.fromEntries(Object.entries(params.value).filter(([,v])=>v!=null&&v!==''))
 if(tab.value==='correlations'&&!ids.some(k=>q[k])){reset();error.value='请从详情进入，或输入一个精确关联标识';return}
 if(['overview','events','correlations','incidents'].includes(tab.value)){
  if(!period.value){
   if(range.value?.length!==2){error.value='请选择完整的时间范围';return}
   q.time_from=range.value[0].toISOString();q.time_to=range.value[1].toISOString()
  }else if(period.value===.25){q.time_from=new Date(Date.now()-900000).toISOString();q.time_to=new Date().toISOString()}
  else q.hours=period.value
 }
 busy.value=true;error.value='';page.value=p
 if(rules.value||tab.value==='overview'){
   cluster.value={}
   api.get(root+'detector').then(({data})=>{if(version===seq)cluster.value=data}).catch(()=>{if(version===seq)cluster.value={deployment:'unconfirmed'}})
 }
 try{
  const {data}=await api.get(root+(notices.value?'notifications':tab.value),{params:{...q,page:p}})
  if(seq===version)result.value=data
 }catch(e){if(seq===version){result.value={};error.value=typeof e.response?.data?.detail==='string'?e.response.data.detail:'查询失败，请核对筛选范围或稍后重试'}}
 finally{if(seq===version)busy.value=false}
}
watch(()=>route.fullPath,()=>{
 open.value=false;request++;version++;result.value={};error.value='';busy.value=false;page.value=1
 const {tab:name,notices:mode,time_from:start,time_to:end,...rest}=route.query
 tab.value=Object.hasOwn(tabs,name)?name:'overview'
 params.value=rest
 range.value=start&&end?[new Date(start),new Date(end)]:[]
 period.value=range.value.length?0:24
 if(tab.value!=='correlations'||ids.some(k=>rest[k]))load()
},{immediate:true})
async function show(row,type=tab.value){
 const seq=++request
 try{
  const data=type==='alert-rules'?row:(await api.get(root+type+'/'+encodeURIComponent(row.id))).data
  if(seq!==request)return
  selected.value=data;kind.value=type;open.value=true
  form.value=type==='alert-rules'?{enabled:data.enabled,level:data.level,...Object.fromEntries(editable.value.map(k=>[k,data[k]]))}:{status:data.status,note:''}
 }catch{ElMessage.error('详情不可用或记录已过期')}
}
async function save(){
 const r=selected.value
 if(kind.value==='alert-rules'){
  if(editable.value.some(k=>!Number.isFinite(form.value[k])))return ElMessage.warning('请补全规则参数')
  try{await ElMessageBox.confirm('保存后等待新一轮检测，历史告警保留原触发条件。','确认保存规则')}catch{return}
 }
 saving.value=true
 try{
  await api.patch(root+kind.value+'/'+r.id,{...form.value,expected_version:r.version})
  open.value=false;ElMessage.success('已保存');load(page.value)
 }catch(e){ElMessage.error(e.response?.status===409?'记录已变化，请重新打开':'保存失败，请检查输入');load(page.value)}
 finally{saving.value=false}
}
async function read(n){
 try{
  await api.post(root+'notifications/'+(n?n.id+'/read':'read-all'),null,{params:n?{}:{until:result.value.watermark}})
  window.dispatchEvent(new Event('system-notices-read'))
  if(n)go('alerts',{alert_id:n.alert_id});else load()
 }catch{ElMessage.error('标记已读失败')}
}
function diagnose(){
 router.push({path:'/agent',state:{diagnosis:{kind:({events:'event',alerts:'alert',incidents:'incident'})[kind.value],id:selected.value.id}}})
}
</script>
<template>
<main class="logs">
<header><h1>日志中心</h1><el-button :loading="busy" @click="load(page)">刷新</el-button></header>
<el-tabs :model-value="tab" @tab-change="name=>go(name)"><el-tab-pane v-for="(t,k) in tabs" :key="k" :name="k" :label="t"/></el-tabs>
<el-card shadow="never">
 <div class="filters" v-if="!rules">
  <template v-if="tab!=='alerts'">
   <el-select v-model="period" aria-label="时间范围"><el-option v-for="[v,t] in periods" :key="v" :value="v" :label="t"/></el-select>
   <el-date-picker v-if="!period" v-model="range" type="datetimerange"/>
  </template>
  <template v-if="['events','incidents','correlations'].includes(tab)">
   <el-select v-model="params.module" placeholder="所属模块" clearable><el-option v-for="(v,k) in modules" :key="k" :label="v" :value="k"/></el-select>
  </template>
  <template v-if="tab==='events'">
   <el-select v-model="params.category" placeholder="默认隐藏普通访问" clearable><el-option v-for="(v,k) in {business:'业务事件',system:'系统运行',technical:'技术访问'}" :key="k" :value="k" :label="v"/></el-select>
   <el-select v-model="params.level" placeholder="全部等级" clearable><el-option v-for="k in levels" :key="k" :label="state(k)" :value="k"/></el-select>
   <el-select v-model="params.outcome" placeholder="全部结果" clearable><el-option v-for="(v,k) in outcomes" :key="k" :value="k" :label="v"/></el-select>
   <el-input v-for="(v,k) in {username:'操作用户名',resource_name:'资源名称',keyword:'事件关键词'}" :key="k" v-model="params[k]" :placeholder="v" clearable @keyup.enter="load()"/>
  </template>
  <template v-if="tab==='incidents'">
   <el-select v-model="params.status" placeholder="处理状态" clearable><el-option v-for="k in statuses" :key="k" :value="k" :label="state(k)"/></el-select>
   <el-input v-model="params.error_code" placeholder="错误码" clearable/><el-input v-model="params.fingerprint" placeholder="异常指纹" clearable/>
  </template>
  <template v-if="tab==='alerts'">
   <el-radio-group :model-value="notices?'notice':'records'" @change="v=>go('alerts',v==='notice'?{notices:'1'}:{})"><el-radio-button value="records">告警记录</el-radio-button><el-radio-button value="notice">站内通知</el-radio-button></el-radio-group>
   <template v-if="notices"><el-select v-model="params.read" clearable placeholder="全部通知"><el-option label="未读" :value="false"/><el-option label="已读" :value="true"/></el-select><el-button v-if="result.unread" @click="read()">全部已读</el-button></template>
   <template v-else><el-select v-model="params.status" placeholder="全部告警" clearable><el-option label="告警中" value="firing"/><el-option label="已恢复" value="recovered"/></el-select><el-tag v-if="params.alert_id" closable @close="reset">已定位单条告警</el-tag></template>
  </template>
  <el-button type="primary" @click="load()">查询</el-button><el-button @click="reset">清空</el-button>
 </div>
 <details v-if="tab==='events'||tab==='correlations'" :open="tab==='correlations'&&!rows.length"><summary>高级筛选与精确关联标识</summary>
  <div class="filters"><el-input v-for="k in [...ids,'actor_user_id','target_user_id','error_code','semantic_code','namespace','stage_code','dependency']" :key="k" v-model="params[k]" :placeholder="k" clearable @keyup.enter="load()"/></div>
 </details>
 <el-alert v-if="error" :title="error" type="error" :closable="false"><el-button link @click="load()">重试</el-button></el-alert>
 <el-skeleton v-else-if="busy" animated :rows="6"/>
 <template v-else>
 <template v-if="tab==='overview'">
  <div class="cards"><button v-for="[t,n,d,q] in cards" :key="t" @click="go(d,q)">{{ t }}<strong>{{ n??'—' }}</strong></button></div>
  <small>前三项按所选时段独立统计，错误与严重错误按各自等级计数。后三项显示当前存量。</small>
  <h3>最近重要异常</h3>
  <el-table :data="result.latest" empty-text="该时段没有重要异常" @row-click="r=>show(r,'events')">
   <el-table-column label="事件" min-width="230"><template #default="{row}">{{ row.description }}</template></el-table-column>
   <el-table-column prop="resource_name" label="涉及对象" min-width="165"/>
   <el-table-column label="发生时间" width="185"><template #default="{row}">{{ time(row.occurred_at) }}</template></el-table-column>
   <el-table-column prop="outcome_label" label="结果"/>
  </el-table>
  <h3>当前告警</h3>
 </template>
 <el-table v-if="tab==='events'" :data="rows" empty-text="没有匹配的日志" @row-click="r=>show(r)">
  <el-table-column label="发生时间" width="175"><template #default="{row}">{{ time(row.occurred_at) }}</template></el-table-column>
  <el-table-column label="事件描述" min-width="240"><template #default="{row}"><strong>{{ row.event_title }}</strong><br><small>{{ row.module_label }} · {{ row.outcome_label }}</small></template></el-table-column>
  <el-table-column label="操作来源" min-width="145"><template #default="{row}">{{ row.actor.display_name }}</template></el-table-column>
  <el-table-column label="涉及对象" min-width="150"><template #default="{row}">{{ row.resource.display_name||'—' }}<small v-if="row.business.owner&&row.business.owner!==row.resource.display_name"> · {{ row.business.owner }}</small></template></el-table-column>
  <el-table-column label="执行结果" width="134"><template #default="{row}"><el-tag :type="tone(row.level)">{{ state(row.level) }}</el-tag> {{ row.outcome_label }}</template></el-table-column>
  <el-table-column label="耗时" width="98"><template #default="{row}">{{ elapsed(row.duration_ms) }}</template></el-table-column>
  <el-table-column width="66" fixed="right"><template #default><el-button link type="primary">详情</el-button></template></el-table-column>
 </el-table>
 <el-table v-if="tab==='incidents'" :data="rows" empty-text="没有匹配的异常" @row-click="r=>show(r)">
  <el-table-column prop="description" label="异常描述" min-width="235"/>
  <el-table-column prop="module_label" label="模块" min-width="110"/>
  <el-table-column label="影响范围" min-width="140"><template #default="{row}">{{ row.affected_users?row.affected_users+' 个账号':row.resource_name||'尚未确认' }}</template></el-table-column>
  <el-table-column prop="count" label="次数" width="80"/>
  <el-table-column label="最近发生" width="185"><template #default="{row}">{{ time(row.last_at) }}</template></el-table-column>
  <el-table-column label="处理状态" min-width="110"><template #default="{row}">{{ state(row.status) }} · 详情</template></el-table-column>
 </el-table>
 <template v-if="tab==='correlations'">
  <p>按发生时间排列，只有明确记录的因果关系才标记为关联原因。当前第 {{ page }} 页，共 {{ result.total||0 }} 条。</p>
  <el-empty v-if="!rows.length" description="尚无关联记录"/>
  <el-timeline><el-timeline-item v-for="r in rows" :key="r.id" :timestamp="time(r.occurred_at)" placement="top" :type="tone(r.level)">
    <el-button link type="primary" @click="show(r,'events')">{{ r.description }}</el-button> · {{ r.resource_name || r.module_label }} · {{ elapsed(r.duration_ms) }}
    <el-button v-if="r.cause_event_id" link @click="show({id:r.cause_event_id},'events')">查看直接原因</el-button>
  </el-timeline-item></el-timeline>
 </template>
 <el-table v-if="notices" :data="rows" empty-text="暂无通知" @row-click="r=>read(r)">
  <el-table-column prop="message" label="通知与检测条件" min-width="260"/>
  <el-table-column label="通知时间" width="185"><template #default="{row}">{{ time(row.created_at) }}</template></el-table-column>
  <el-table-column width="140"><template #default="{row}">{{ row.read?'已读':'未读' }} · 查看告警</template></el-table-column>
 </el-table>
 <el-table v-if="tab==='overview'||(tab==='alerts'&&!notices)" :data="tab==='overview'?result.active:rows" empty-text="暂无告警" @row-click="r=>show(r,'alerts')">
  <el-table-column label="告警与检测对象" min-width="200"><template #default="{row}">{{ row.name }}<br><small>{{ row.display }}</small></template></el-table-column>
  <el-table-column label="触发依据" min-width="235"><template #default="{row}">{{ metric(row.trigger_details) }}<br><small>{{ row.condition }}</small></template></el-table-column>
  <el-table-column label="等级与状态" width="140"><template #default="{row}"><el-tag :type="tone(row.level)">{{ state(row.level) }}</el-tag> {{ state(row.status) }}</template></el-table-column>
  <el-table-column label="触发时间" width="182"><template #default="{row}">{{ time(row.created_at) }}</template></el-table-column>
  <el-table-column label="持续时间" width="115"><template #default="{row}">{{ span(row.duration_seconds) }}</template></el-table-column>
  <el-table-column width="68"><template #default><el-button link>详情</el-button></template></el-table-column>
 </el-table>
 <section v-if="result.service" class="service">
  <h3>告警检测服务 · {{ result.service.task }}</h3>
  <p>每 {{ result.service.period_seconds }} 秒检测 · {{ result.service.enabled?'已启用':'已停用' }} · {{ cluster.deployment?state(cluster.deployment):'正在核实部署状态' }} · {{ state(result.service.state) }}</p>
  <p v-if="cluster.job">{{ cluster.job }} · {{ state(cluster.job_state) }} · 最近调度 {{ time(cluster.last_schedule) }}</p>
  <template v-if="result.service.created_at">
   <p>启动 {{ time(result.service.created_at) }}　完成 {{ time(result.service.finished_at) }}　耗时 {{ elapsed(result.service.duration_ms) }}</p>
   <p>应检测 {{ result.service.expected }} 项　完成 {{ result.service.counts.completed||0 }}　失败 {{ result.service.counts.failed||0 }}　跳过 {{ (result.service.counts.skipped||0)+(result.service.counts.disabled||0) }}　超时 {{ result.service.counts.timeout||0 }}</p>
   <details v-if="result.service.results"><summary>查看各项执行结果</summary><p v-for="(v,k) in result.service.results" :key="k">{{ rows.find(r=>r.id===k)?.name||k }}　{{ state(v) }}</p></details>
  </template>
  <p v-else>尚未收到执行记录，无法判断被测对象是否健康。</p>
  <p v-if="tab==='overview'">日志采集 · 当前进程排队 {{ result.queue_depth }} 条，未入库 {{ result.dropped }} 条，最近写入 {{ time(result.last_write) }}</p>
 </section>
 <el-table v-if="rules" :data="rows" empty-text="未找到规则" @row-click="r=>show(r)">
  <el-table-column label="规则" min-width="175"><template #default="{row}">{{ row.name }}<br><small>{{ state(row.level) }} · {{ row.enabled?'已启用':'已停用' }}</small></template></el-table-column>
  <el-table-column prop="condition" label="触发条件" min-width="220"/>
  <el-table-column label="检测状态与结果" min-width="200"><template #default="{row}"><el-tag :type="tone(row.evaluation_state)">{{ row.evaluation_state==='pending'?'等待新配置检测':state(row.evaluation_state) }}</el-tag><br>{{ summary(row) }}</template></el-table-column>
  <el-table-column label="最近检测" width="180"><template #default="{row}">{{ time(row.evaluated_at) }}</template></el-table-column>
  <el-table-column width="110"><template #default><el-button link type="primary">详情与编辑</el-button></template></el-table-column>
 </el-table>
 <el-pagination v-if="!rules&&tab!=='overview'" :current-page="page" :total="result.total||0" :page-size="20" layout="total,prev,pager,next" @current-change="load"/>
 </template>
</el-card>
<el-drawer v-model="open" size="min(600px,100vw)" title="记录详情">
 <div v-if="selected" class="drawer">
  <template v-if="kind!=='alert-rules'">
   <el-button type="primary" plain @click="diagnose">AI 只读诊断</el-button>
   <el-button v-if="selected.run_id&&selected.has_run!==false" @click="router.push({path:'/admin/agent',query:{run_id:selected.run_id}})">助手链路</el-button>
   <el-button v-if="selected.tool_call_id&&selected.run_id" @click="router.push({path:'/admin/tools',query:{tab:'audit',time_basis:'run',days:0,run_id:selected.run_id,tool_call_id:selected.tool_call_id}})">工具审计</el-button>
   <el-button v-if="selected.operation_id&&selected.stage_code==='operation_audits'" @click="router.push({path:'/admin/tools',query:{operation_id:selected.operation_id}})">操作审计</el-button>
   <el-button v-if="selected.operation_id" @click="link('operation_id',selected.operation_id)">操作时间线</el-button>
   <el-button v-if="selected.http_request_id" @click="link('http_request_id',selected.http_request_id)">请求时间线</el-button>
  </template>
  <LogEvent v-if="kind==='events'" :row="selected" @link="link"/>
  <template v-if="kind==='incidents'">
   <h2>{{ selected.description }}</h2>
   <p>首次 {{ time(selected.first_at) }}　最近 {{ time(selected.last_at) }}</p>
   <p>发生 {{ selected.count }} 次 · 影响账号 {{ selected.affected_users??'尚未确认' }}</p>
   <el-button link @click="link('incident_id',selected.id)">查看关联时间线</el-button>
   <h3>近期证据 · 最多 30 条</h3>
   <p v-for="e in selected.events" :key="e.id"><el-button link type="primary" @click="show(e,'events')">{{ time(e.occurred_at) }} · {{ e.description }}</el-button> {{ e.resource_name }} {{ e.business.owner }}</p>
   <h3>人工处理 · {{ state(selected.status) }}</h3><small>人工处理状态与实际故障恢复分别记录。</small>
   <p v-for="a in selected.actions" :key="a.id">{{ time(a.created_at) }} · {{ a.actor_name||'账号未确认' }} · {{ state(a.before) }} → {{ state(a.after) }} {{ a.note }}</p>
   <template v-if="selected.status!=='resolved'">
    <el-select v-model="form.status"><el-option v-for="v in statuses" :key="v" :value="v" :label="state(v)"/></el-select>
    <el-input type="textarea" v-model="form.note" maxlength="256" placeholder="处理备注，请勿填写敏感信息"/>
    <el-button type="primary" :loading="saving" @click="save">提交处理</el-button>
   </template>
  </template>
  <template v-if="kind==='alerts'">
   <h2>{{ selected.name }} · {{ state(selected.status) }}</h2>
   <p>{{ selected.display }} · {{ selected.condition }}</p>
   <h3>首次触发 · {{ time(selected.created_at) }}</h3>
   <LogEvidence :m="selected.trigger_details" :limit="selected.rule_snapshot?.consecutive"/>
   <p v-if="selected.recovered_at">恢复于 {{ time(selected.recovered_at) }} · 持续 {{ span(selected.duration_seconds) }}</p>
   <h3>当前检测 · {{ state(selected.evaluation_state) }}</h3>
   <LogEvidence :m="selected.check?.measurement"/>
   <el-button v-if="selected.event_id" @click="show({id:selected.event_id},'events')">关联事件</el-button>
   <el-button v-if="selected.incident_id" @click="show({id:selected.incident_id},'incidents')">关联异常</el-button>
  </template>
  <template v-if="kind==='alert-rules'">
   <h2>{{ selected.name }}</h2><p>{{ selected.condition }}</p>
   <h3>规则设置</h3>
   <el-form label-position="left" label-width="180px">
    <el-form-item label="启用"><el-switch v-model="form.enabled"/></el-form-item>
    <el-form-item label="等级"><el-select v-model="form.level"><el-option label="警告" value="WARNING"/><el-option label="严重" value="CRITICAL"/></el-select></el-form-item>
    <el-form-item v-for="k in editable" :key="k" :label="options[k]"><el-input-number v-model="form[k]" :min="k==='threshold'?0.01:1" :max="k==='window_minutes'?1440:k==='min_samples'?10000:100" :precision="k==='threshold'?2:0"/></el-form-item>
    <el-button type="primary" :loading="saving" @click="save">保存规则</el-button>
   </el-form>
   <h3>检测对象 · {{ selected.checks.length }} 项</h3>
   <el-empty v-if="!selected.checks.length" description="尚无对象证据"/>
   <LogEvidence v-for="c in selected.checks" :key="c.id" :status="c.state" :limit="selected.consecutive" :m="c.measurement"/>
  </template>
 </div>
</el-drawer>
</main>
</template>
<style scoped>
.logs{max-width:1500px;margin:auto;overflow-wrap:anywhere;color:var(--el-text-color-primary)}
header,.filters,.cards{display:flex;align-items:center;gap:12px;flex-wrap:wrap}
header{justify-content:space-between}.filters{margin:8px 0 18px}.filters :is(.el-select,.el-input){width:160px}
.cards button{flex:1;min-width:120px;text-align:left;border:1px solid var(--el-border-color-lighter);border-radius:12px;padding:16px;background:var(--el-fill-color-light);color:inherit;cursor:pointer}
.cards button:hover{border-color:var(--el-color-primary)}.cards strong{display:block;font-size:25px;margin-top:10px}
small{color:var(--el-text-color-secondary);line-height:1.8}.service{margin:18px 0;padding:12px 20px;border-radius:12px;background:var(--el-fill-color-light)}
.drawer{line-height:1.75;overflow-wrap:anywhere}.drawer .el-button{margin:5px}.el-pagination{overflow:auto;margin-top:18px}
details{margin:14px 0}summary,:deep(.el-table__row){cursor:pointer}
:deep(.el-table .cell){word-break:break-word;white-space:normal}
@media(max-width:650px){.filters :is(.el-input,.el-select){flex:1 1 130px}.logs :deep(.el-card__body){padding:10px}.service{padding:10px}}
</style>
