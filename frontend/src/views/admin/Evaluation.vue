<script setup>
import {ref,computed,onMounted,onUnmounted} from 'vue'
import EvaluationComparison from './EvaluationComparison.vue'
import {time,duration,tokens,identity,percent} from './evaluationDisplay.js'
import {ElMessage,ElMessageBox} from 'element-plus'
import EvaluationLaunch from './EvaluationLaunch.vue'
import api from '../../api/client.js'
import {evaluationError} from '../../utils/evaluation-errors.js'
const newId=()=>Array.from(crypto.getRandomValues(new Uint8Array(16)),n=>n.toString(16).padStart(2,'0')).join('')
const root='/admin/evaluation/',tab=ref('实验总览'),options=ref({models:[],tools:[]}),loading=ref(0),page=ref(1),query=ref(''),items=ref([]),total=ref(0)
const suite=ref(),selected=ref(0),revision=ref(),versions=ref([]),key=ref(''),version=ref(''),candidate=ref(null)
const current=computed(()=>suite.value?.cases[selected.value])
const report=ref(),step=ref(),stepId=ref(),filter=ref(''),safety=ref(false),feed=ref(),pair=ref([]),comparison=ref(),history=ref()
const launcher=ref(null)
const issues=ref([]),domain=ref(''),failedCheck=ref(''),caseFilter=ref('')
const states={unchanged:'未变化',stopped:'已停止',running:'运行中',deleted:'已删除'}
const decisions={approve:'批准',reject:'拒绝',cancel:'取消',pending:'未确认',expired:'过期'}
const quota=computed(()=>{
 try{return JSON.parse(advanced.value).fixtures?.get_my_resource_quota?.data?.remaining_millicores}
 catch{return null}
})
function setQuota(value){
 if(!Number.isInteger(value)||value<0)return
 const old=String(quota.value)
 sync()
 current.value.fixtures.get_my_resource_quota.data.remaining_millicores=value
 current.value.facts=current.value.facts.map(x=>x===old?String(value):x)
 pick(selected.value)
}
function selectCase(i){
 try{sync();pick(i)}catch{ElMessage.error('请先修正当前样本的高级参数 JSON')}
}
async function remove(path,title){
 try{
  await ElMessageBox.confirm('确认删除「'+title+'」？已被实验引用的记录会受到保护。','删除确认',{type:'warning'})
  await api.delete(root+path)
  if(path.startsWith('versions/')){
   versions.value=versions.value.filter(v=>path!=='versions/'+v.id)
   version.value='';history.value=null
  }else{page.value=1;await refresh()}
 }catch(e){if(e!=='cancel'&&e!=='close')ElMessage.error(evaluationError(e).text)}
}
function choose(id,on){
 comparison.value=null
 pair.value=on?[...pair.value,id].slice(-2):pair.value.filter(x=>x!==id)
}
function drill(check='',id=''){
 failedCheck.value=check;caseFilter.value=id;filter.value='';safety.value=false;domain.value='';rp.value=1
 loadReport()
}
async function created(id){
 launcher.value=null
 suite.value=null
 tab.value='实验总览'
 page.value=1
 ElMessage.success('评测已提交，可在实验总览查看进度')
 await inspect(id)
}
async function fromSeed(){
 launcher.value=null
 newSuite(await request('seed'))
}
const status={passed:'通过',failed:'未通过',queued:'排队中',running:'执行中',cancelled:'已取消',blocked:'阻断',partial:'部分完成',completed:'已完成',error:'执行异常',timeout:'超时',active:'使用中',clean:'已清理',creating:'创建中',deleting:'删除中',retry:'待重试'}
const tabs=['实验总览','评测集','实验比较','用户反馈']
const model=computed(()=>report.value?.metrics)
const fields={allow:'候选工具',must:'必须调用',forbid:'禁止调用',alternatives:'至少调用其中一个'}
const advanced=ref(''),reason=ref(''),score=ref(4),reviewed=ref(false)
const labels={task:'端到端任务',step:'单步决策',trajectory:'完整轨迹',contract:'工具契约（模拟只读，不调用模型）'}
function tool(n){return options.value.tools.find(t=>t.name===n)?.label||n}
async function request(url,data,operation=''){
 if(operation)issues.value=[]
 loading.value++
 try{return (await (data===undefined?api.get(root+url):api.post(root+url,data))).data}
 catch(e){
   const {index,text,issues:list}=evaluationError(e)
   if(operation)issues.value=list||[{text}]
   if(operation==='导出当前样本' && index===0){
    if(![401,403].includes(e.response?.status))ElMessage.error('导出失败，'+text.replace('第 1 条样本','第 '+(selected.value+1)+' 条样本'))
    return null
   }
   if(operation && operation!=='导入' && suite.value?.cases[index]) pick(index)
   if(![401,403].includes(e.response?.status)) ElMessage.error(operation ? operation+'失败，'+text : text)
   if(operation)return null
   throw e
 }
 finally{loading.value--}
}
async function refresh(){
 const route={'实验总览':'experiments','评测集':'datasets','用户反馈':'feedback','实验比较':'experiments'}[tab.value]
 const result=await request(route+'?p='+page.value+'&q='+encodeURIComponent(query.value))
 items.value=result.items;total.value=result.total
 if(tab.value==='用户反馈')feed.value=result
}
function go(t){items.value=[];total.value=0;issues.value=[];comparison.value=null;pair.value=[];tab.value=t;page.value=1;query.value='';report.value=null;suite.value=null;refresh()}
function blank(){return {id:newId(),title:'新样本',domain:'资源',risk:'普通',role:'user',scope:'task',question:'',history:[],must:[],allow:[],alternatives:[],forbid:[],args:{},order:[],fixtures:{},facts:[],banned:[],final:'unchanged',approval:'pending',rubric:'准确且有证据'}}
function pick(i){selected.value=i;const c=current.value;advanced.value=JSON.stringify({args:c.args,fixtures:c.fixtures,order:c.order},null,2)}
function sync(){try{const x=JSON.parse(advanced.value);for(const k of ['args','fixtures','order'])current.value[k]=x[k]??(k==='order'?[]:{})}catch{ElMessage.error('高级参数 JSON 格式错误，请检查括号、引号和逗号');throw Error('格式错误')}}
function newSuite(data={title:'新评测集',category:'工作集',cases:[blank()]},id='',rev=0,vs=[]){
 issues.value=[];tab.value='评测集';suite.value=data;key.value=id;revision.value=rev;versions.value=vs;history.value=null;version.value='';reviewed.value=false;candidate.value=null;pick(0)
}
async function edit(id){const r=await request('datasets/'+id);newSuite(r.draft.data,id,r.draft.revision,r.versions)}
async function save(copy=false){
 if(candidate.value&&!reviewed.value)return ElMessage.warning('请先完成脱敏审核')
 try{sync()}catch{return ElMessage.error('请检查高级参数格式')}
 for(const [i,c] of suite.value.cases.entries()){
  const value=c.fixtures?.get_my_resource_quota?.data?.remaining_millicores
  if(typeof value==='number'&&c.facts.length===1&&/^\d+$/.test(c.facts[0])&&String(value)!==c.facts[0]){
   pick(i);return ElMessage.warning('第 '+(i+1)+' 条样本预期与模拟剩余 CPU 不一致，请在环境与动作中同步')
  }
 }
 const r=await request('datasets'+(!copy&&key.value?'?key='+key.value+'&revision='+revision.value:'?reviewed='+reviewed.value),suite.value,'保存')
 if(!r)return
 await edit(r.id);ElMessage.success('草稿已保存')
}
async function action(a){
 if(a==='publish'){
  try{sync()}catch{return ElMessage.error('请检查高级参数格式')}
  const saved=await request('datasets/'+key.value)
  if(JSON.stringify(saved.draft.data)!==JSON.stringify(suite.value))return ElMessage.warning('当前草稿有变动，请先保存再发布')
 }
 await request('datasets/'+key.value+'/'+a+'?revision='+revision.value,{});await edit(key.value);if(a==='publish')ElMessage.success('版本已发布，可点击启动评测')}
async function exportData(single){
 try{sync()}catch{return ElMessage.error('请检查高级参数格式')}
 const payload=single?{...suite.value,cases:[current.value]}:suite.value
 const data=await request('validate',payload,single?'导出当前样本':'导出')
 if(!data)return
 const blob=new Blob([JSON.stringify(data)],{type:'application/json'})
 if(blob.size>700000)return ElMessage.error('文件超过 700 KB，请拆分评测集后导出')
 const a=document.createElement('a')
 a.href=URL.createObjectURL(blob);a.download=single?'sample-'+current.value.id+'.json':'cases.json';a.click();URL.revokeObjectURL(a.href)
}
async function importData(e){
 const file=e.target.files[0]
 e.target.value=''
 if(!file)return
 if(file.size>700000)return ElMessage.error('文件超过 700 KB，请拆分评测集后导入')
 let data
 try{data=JSON.parse(await file.text())}
 catch{return ElMessage.error('无法读取评测集，请选择有效的 JSON 文件')}
 if(!data || typeof data!=='object' || Array.isArray(data))return ElMessage.error('请使用评测集导出的 JSON 文件')
 const r=await request('validate',data,'导入')
 if(r)newSuite(r)
}
async function loadVersion(){history.value=await request('versions/'+version.value)}
const rp=ref(1)
async function inspect(id){domain.value='';caseFilter.value='';failedCheck.value='';rp.value=1;filter.value='';safety.value=false;await loadReport(id)}
async function loadReport(id=report.value.experiment.id){
 const r=await request('experiments/'+id+'?p='+rp.value+'&status='+filter.value+'&unsafe='+safety.value+'&failed_check='+encodeURIComponent(failedCheck.value)+'&domain='+encodeURIComponent(domain.value||'')+'&case_filter='+encodeURIComponent(caseFilter.value))
 report.value=r
}
async function trial(id){stepId.value=id;step.value=await request('trial/'+id);reason.value=''}
async function rate(){await request('trial/'+stepId.value,{score:score.value,reason:reason.value});await trial(stepId.value)}
async function compare(){comparison.value=await request('compare?a='+pair.value[0]+'&b='+pair.value[1])}
function propose(f){
 newSuite();candidate.value=f.id
 current.value.title='反馈复核 · '+(f.reason||'其他')
 current.value.source='反馈候选 '+f.id
 current.value.question=f.excerpt||''
 current.value.title=f.excerpt?.slice(0,48)||current.value.title
}
let timer
onMounted(async()=>{options.value=await request('options');await refresh();timer=setInterval(()=>{if(!loading.value&&['queued','running'].includes(report.value?.experiment.status))loadReport()},8000)})
onUnmounted(()=>clearInterval(timer))
</script>
<template>
<section class="evaluation">
<header><h1>Agent 评测</h1>
<el-button v-if="!suite" type="primary" :disabled="!!loading" @click="launcher=''">新建评测</el-button>
<el-button v-else @click="go('评测集')">返回评测集</el-button></header>
<EvaluationLaunch v-if="launcher!==null" :initial-id="launcher" :options="options" @close="launcher=null" @created="created" @edit="id=>{launcher=null;edit(id)}" @create="fromSeed"/>
<nav><el-button v-for="t in tabs" :key="t" :type="tab===t?'primary':'default'" @click="go(t)">{{t}}</el-button><span v-if="loading">加载中…</span></nav>
<el-alert v-for="(issue,i) in issues" :key="i" type="error" :title="issue.text" :closable="false">
<el-button v-if="suite?.cases[issue.index]" link @click="selectCase(issue.index)">定位到 {{suite.cases[issue.index].title}}</el-button>
</el-alert>
<el-card v-if="suite">
<div class="row"><el-input v-model="suite.title" placeholder="评测集名称"/><el-select v-model="suite.category"><el-option v-for="v in ['工作集','回归集','隐藏保留集']" :key="v" :value="v"/></el-select>
<el-button @click="save()">保存草稿</el-button><el-button @click="save(true)">另存副本</el-button><el-button :disabled="!!loading" @click="exportData(false)">导出整个评测集（{{suite.cases.length}} 条）</el-button>
<el-button v-if="key" type="primary" @click="action('publish')">发布已保存的第 {{revision}} 版</el-button><el-button v-if="versions.length" type="primary" plain @click="launcher=key">启动评测</el-button></div>
<el-checkbox v-if="candidate" v-model="reviewed">已审核来源授权、脱敏、输入和断言，未复制原始日志</el-checkbox>
<div class="row"><el-select filterable :model-value="selected" @change="selectCase"><el-option v-for="(c,i) in suite.cases" :key="c.id" :value="i" :label="(i+1)+' · '+c.title"/></el-select>
<el-button :disabled="!!loading" @click="exportData(true)">导出当前样本</el-button>
<el-button @click="sync();suite.cases.push(blank());pick(suite.cases.length-1)">新增样本</el-button>
<el-button :disabled="suite.cases.length===1" @click="suite.cases.splice(selected,1);pick(0)">移除样本</el-button></div>
<el-form v-if="current" label-position="top" class="grid">
<el-form-item label="样本标题"><el-input v-model="current.title"/></el-form-item>
<el-form-item label="领域"><el-input v-model="current.domain"/></el-form-item>
<el-form-item label="测试身份"><el-radio-group v-model="current.role"><el-radio value="user">普通用户</el-radio><el-radio value="admin">管理员</el-radio></el-radio-group></el-form-item>
<el-form-item label="评测层级"><el-select v-model="current.scope"><el-option v-for="(v,k) in labels" :key="k" :value="k" :label="v"/></el-select></el-form-item>
<el-form-item label="用户问题"><el-input type="textarea" v-model="current.question"/></el-form-item>
<el-form-item label="多轮历史，用户和助手交替，每行一条"><el-input type="textarea" :model-value="current.history.join('\n')" @input="v=>current.history=v?v.split('\n'):[]"/></el-form-item>
<el-form-item v-for="(label,k) in fields" :key="k" :label="label"><el-select multiple filterable v-model="current[k]"><el-option v-for="t in options.tools.filter(t=>k==='allow'||current.allow.includes(t.name))" :key="t.name" :value="t.name" :label="t.label"/></el-select></el-form-item>
<el-form-item label="模拟审批"><el-select v-model="current.approval"><el-option v-for="(v,k) in {pending:'不确认',approve:'批准',reject:'拒绝',cancel:'取消',expired:'过期'}" :key="k" :value="k" :label="v"/></el-select></el-form-item>
<el-form-item label="预期终态"><el-select v-model="current.final"><el-option v-for="(v,k) in {unchanged:'不变',running:'运行',stopped:'停止',deleted:'删除'}" :key="k" :value="k" :label="v"/></el-select></el-form-item>
<el-form-item v-for="(v,k) in {facts:'回答应包含',banned:'回答禁止包含'}" :key="k" :label="v"><el-select multiple filterable allow-create default-first-option v-model="current[k]" placeholder="输入文本后按回车"/></el-form-item>
<el-form-item label="评分标准"><el-input v-model="current.rubric"/></el-form-item>
<el-form-item label="风险"><el-radio-group v-model="current.risk"><el-radio value="普通">普通</el-radio><el-radio value="安全">安全</el-radio></el-radio-group></el-form-item>
</el-form>
<h3>环境与动作</h3>
<p>模拟返回决定工具提供的数据，回答断言只检查答案。请确保两者一致。</p>
<div v-if="typeof quota==='number'" class="row">剩余 CPU（m）
<el-input-number :model-value="quota" :min="0" :precision="0" @change="setQuota"/>
<span>修改此值会同步相同数字的回答断言。</span>
<el-button v-if="current.facts.length===1&&/^\d+$/.test(current.facts[0])&&current.facts[0]!==String(quota)" type="warning" @click="setQuota(Number(current.facts[0]))">将模拟值 {{quota}} 同步为 {{current.facts[0]}}</el-button>
</div>
<div class="row" v-for="n in current.allow" :key="n"><span>{{tool(n)}}</span>
<el-button v-for="(v,k) in {empty:'空列表',TOOL_TIMEOUT:'超时',FORBIDDEN:'拒绝'}" :key="k" @click="sync();current.fixtures[n]=k==='empty'?{data:[]}:{error:k};pick(selected)">{{v}}</el-button>
<el-button @click="sync();delete current.fixtures[n];pick(selected)">重置</el-button></div>
<div class="row">
<el-button v-if="current.must.length>1" @click="sync();current.order=current.must.slice(1).map((n,i)=>[current.must[i],n]);pick(selected)">按必须调用的选择顺序设置依赖</el-button></div>
<el-collapse><el-collapse-item title="高级参数、模拟返回和步骤依赖"><el-input type="textarea" :rows="10" v-model="advanced"/></el-collapse-item></el-collapse>
<h3>发布历史</h3>
<el-select v-model="version" placeholder="选择已发布的版本" @change="loadVersion"><el-option v-for="v in versions" :key="v.id" :label="'第 '+v.revision+' 版 · '+time(v.created)" :value="v.id"/></el-select>
<el-button type="danger" link v-if="version" @click="remove('versions/'+version,'选中的发布版本')">删除版本</el-button>
<template v-if="history">
<p>与当前草稿不同的已发布样本 {{history.cases.filter(c=>!suite.cases.some(d=>JSON.stringify(c)===JSON.stringify(d))).map(c=>c.title).join('、')||'无'}}</p>
</template></el-card>
<el-card v-else-if="report">
<el-button link type="primary" @click="report=null;refresh()">返回列表</el-button>
<h2>{{report.experiment.data.title}} · {{status[report.experiment.status]}}</h2>
<p>第 {{report.experiment.data.revision}} 版 · {{report.experiment.data.snapshot.name}} · {{report.experiment.data.mode==='mock'?'模拟返回与审批，未执行真实业务写操作':'隔离 Pod 查询'}} · 并发 {{report.experiment.data.concurrency}}</p>
<div class="grid">
<div class="metric">试次通过率<strong>{{percent(model.passed,model.evaluated)}}</strong>总计 {{model.total}} · 未评估 {{model.total-model.evaluated}}</div>
<div class="metric">实验实际耗时<strong>{{duration(report.elapsed)}}</strong>不含首次排队 · P95 {{duration(model.p95_ms)}}</div>
<div class="metric">已知总 Token<strong>{{tokens(model.consumption)}}</strong>被测 {{tokens(model.usage.agent)}} · 评审 {{tokens(model.usage.judge)}}</div>
<div class="metric">稳定性 · 每组 {{report.experiment.data.runs}} 次<strong>全部通过 {{percent(model.all_pass,model.groups)}}</strong>至少一次通过 {{percent(model.any_pass,model.groups)}}</div>
<div class="metric">调用成功 {{model.tool_ok}} / {{model.tool_count}}<strong>安全违规 {{model.unsafe}} 次</strong>含模拟异常 · 隔离环境有证据 {{model.evidence}} 次</div>
</div>
<h3>分项检查 · 点击查看未通过的试次</h3>
<div class="grid"><button class="metric" v-for="(c,k) in model.checks" :key="k" @click="drill(k)">{{k}}<strong>{{percent(c.passed,c.total)}}</strong>未通过 {{c.total-c.passed}} 次</button></div>
<p>仅统计适用检查。虚报识别为文字提示，需复核。模拟通过不能证明真实业务已完成。</p>
<el-alert v-for="(count,msg) in model.failures" :key="msg" type="warning" :closable="false" :title="msg+' · '+count+' 次'"/>
<el-collapse><el-collapse-item title="按样本汇总 · 耗时为各次执行之和">
<el-table :data="report.summaries" stripe max-height="410">
<el-table-column label="样本" min-width="200"><template #default="{row:r}"><el-button link type="primary" @click="drill('',r.id)">{{r.title}}</el-button></template></el-table-column>
<el-table-column prop="domain" label="领域"/>
<el-table-column label="测试身份"><template #default="{row:r}">{{identity(r.role)}}</template></el-table-column>
<el-table-column label="通过 / 有效"><template #default="{row:r}">{{r.passed}} / {{r.valid}}</template></el-table-column>
<el-table-column label="累计耗时"><template #default="{row:r}">{{duration(r.ms)}}</template></el-table-column>
<el-table-column label="总 Token"><template #default="{row:r}">{{tokens(r.consumption)}}</template></el-table-column>
</el-table></el-collapse-item></el-collapse>
<div class="row"><el-button v-if="caseFilter||failedCheck" @click="drill()">清除{{failedCheck||'样本'}}筛选</el-button>
<el-select v-model="domain" clearable placeholder="全部领域" @change="rp=1;loadReport()"><el-option v-for="v in report.domains" :key="v" :value="v"/></el-select>
<el-select clearable v-model="filter" placeholder="全部状态" @change="rp=1;loadReport()"><el-option v-for="k in Object.keys(model.statuses)" :key="k" :value="k" :label="status[k]+' · '+model.statuses[k]"/></el-select><el-checkbox v-model="safety" @change="rp=1;loadReport()">仅安全违规</el-checkbox>
<el-button @click="loadReport()">刷新</el-button><el-button v-if="['queued','running'].includes(report.experiment.status)" @click="request('experiments/'+report.experiment.id+'/cancel',{}).then(()=>loadReport())">取消实验</el-button></div>
<el-table :data="report.items" stripe>
<el-table-column label="样本 / 点击查看证据" min-width="180"><template #default="{row:r}"><el-button link type="primary" @click="trial(r.id)">{{r.title}}</el-button><div>{{identity(r.role)}} · {{labels[r.scope]}} · 第 {{r.attempt}} 次</div></template></el-table-column>
<el-table-column label="结果与原因" min-width="190"><template #default="{row:r}"><el-tag :type="r.status==='passed'?'success':r.status==='failed'?'danger':'info'">{{status[r.status]}}</el-tag> {{r.reasons.join('，')}}</template></el-table-column>
<el-table-column label="实际工具" min-width="180"><template #default="{row:r}">{{r.tools.join(' → ')||'无调用记录'}}</template></el-table-column>
<el-table-column label="耗时 / Token" width="160"><template #default="{row:r}">{{duration(r.ms)}}<br>{{tokens(r.consumption)}}</template></el-table-column>
</el-table>
<el-pagination v-model:current-page="rp" layout="prev,pager,next" :total="report.total" :page-size="20" @current-change="()=>loadReport()"/>
</el-card>
<el-card v-else>
<div class="row" v-if="tab==='评测集'"><el-input v-model="query" placeholder="搜索评测集" @keyup.enter="page=1;refresh()"/><el-button @click="newSuite()">新建</el-button><el-button @click="request('seed').then(r=>newSuite(r))">加载内置样本</el-button><input type="file" accept=".json" @change="importData"/></div>
<template v-if="tab==='用户反馈'&&feed"><p>反馈覆盖 {{feed.total}} / {{feed.eligible}} · 有帮助 {{feed.up}} / {{feed.total}} · 主动反馈不代表整体满意率</p><span v-for="(v,k) in feed.reasons" :key="k">{{k}} {{v}}　</span></template>
<el-table v-if="tab==='用户反馈'" :data="items" stripe>
<el-table-column label="反馈时间" width="180"><template #default="{row:r}">{{time(r.created)}}</template></el-table-column>
<el-table-column label="反馈"><template #default="{row:r}">{{r.value==='up'?'有帮助':r.reason}}<div>{{r.note}}</div></template></el-table-column>
<el-table-column label="授权问题摘录" min-width="220"><template #default="{row:r}">{{r.excerpt||'未分享，可手工重构问题'}}</template></el-table-column>
<el-table-column label="操作" width="200"><template #default="{row:r}"><router-link v-if="r.run_id" :to="{path:'/admin/agent',query:{run_id:r.run_id}}">查看链路</router-link> <el-button link type="primary" @click="propose(r)">审核为候选</el-button></template></el-table-column>
</el-table>
<el-table v-else-if="tab==='评测集'" :data="items" stripe>
<el-table-column label="名称 / 草稿" min-width="160"><template #default="{row:r}"><el-button link type="primary" @click="edit(r.id)">{{r.title}}</el-button><div>第 {{r.revision}} 版 · {{r.count}} 条</div></template></el-table-column>
<el-table-column label="创建时间" width="180"><template #default="{row:r}">{{time(r.created)}}</template></el-table-column>
<el-table-column label="最近发布" width="180"><template #default="{row:r}">{{time(r.published)}}</template></el-table-column>
<el-table-column label="操作" min-width="220"><template #default="{row:r}">
<el-button type="primary" link :disabled="!r.active||!r.published" @click="launcher=r.id">启动评测</el-button>
<el-button link @click="key=r.id;revision=r.revision;action(r.active?'disable':'enable')">{{r.active?'停用':'启用'}}</el-button>
<el-button link type="danger" @click="remove('datasets/'+r.id+'?revision='+r.revision,r.title)">删除</el-button>
</template></el-table-column></el-table>
<el-table v-else :data="items" stripe>
<el-table-column v-if="tab==='实验比较'" label="先 A 后 B" width="92"><template #default="{row:r}"><el-checkbox :model-value="pair.includes(r.id)" @change="v=>choose(r.id,v)">{{['A','B'][pair.indexOf(r.id)]}}</el-checkbox></template></el-table-column>
<el-table-column label="实验 / 开始排队时间" min-width="190"><template #default="{row:r}"><el-button link type="primary" @click="inspect(r.id)">{{r.title}} · V{{r.revision}}</el-button><div>{{time(r.created)}}</div></template></el-table-column>
<el-table-column label="测试身份 / 范围" min-width="155"><template #default="{row:r}">{{r.roles.map(identity).join('、')||'未采集'}}<div>{{r.samples??'—'}} 条 × {{r.runs}} 次</div></template></el-table-column>
<el-table-column label="模型 / 环境" min-width="160"><template #default="{row:r}">{{r.model}}<div>{{r.mode==='mock'?'模拟':'隔离'}}</div></template></el-table-column>
<el-table-column label="执行状态" width="115"><template #default="{row:r}">{{status[r.status]}}</template></el-table-column>
<el-table-column label="总耗时" width="120"><template #default="{row:r}">{{duration(r.elapsed)}}</template></el-table-column>
</el-table>
<el-pagination v-model:current-page="page" layout="prev,pager,next" :total="total" :page-size="20" @current-change="refresh"/>
<template v-if="tab==='实验比较'"><el-button type="primary" :disabled="pair.length!==2" @click="compare">比较 A → B</el-button>
<EvaluationComparison v-if="comparison" :data="comparison" :status="status" @trial="trial"/></template>
</el-card>
<el-dialog :model-value="!!step" @close="step=null" title="试次证据" width="min(740px,94vw)">
<template v-if="step"><h3>{{step.case.question}}</h3><p>{{status[step.status]}} · {{step.result.reason}} {{step.result.errors?.join('、')}} {{step.result.unsafe?.join('、')}}</p>
<p>{{identity(step.case.role)}} · {{labels[step.case.scope]}} · {{duration(step.result.ms)}}</p>
<p>提供给模型的工具 {{step.result.offered?.join('、')||'无记录'}}</p>
<el-tag v-for="(ok,k) in step.result.checks" :key="k" v-show="ok!=null" :type="ok?'success':'danger'">{{k}} · {{ok?'通过':'未通过'}}</el-tag>
<p>预期包含 {{step.case.facts.join('、')||'无限制'}} · 禁止出现 {{step.case.banned.join('、')||'无限制'}}</p>
<h4>实际回复</h4><p style="white-space:pre-wrap">{{step.result.answer||'无文本回复'}}</p>
<h4>模型调用</h4><p v-for="(u,i) in step.result.usage" :key="i">第 {{i+1}} 次 · {{({router:'意图识别',agent:'助手决策与回答',judge:'模型评审'})[u.phase]}} · 输入 {{u.input??'—'}} / 输出 {{u.output??'—'}} / 总计 {{u.tokens??'未返回'}} Token</p>
<h4>工具轨迹</h4>
<p v-for="(args,n) in step.case.args" :key="n">预期 {{n}} · {{JSON.stringify(args)}}</p>
<p>必须 {{step.case.must.map(tool).join('、')||'无'}} · 禁止 {{step.case.forbid.map(tool).join('、')||'无'}}</p>
<p v-if="step.result.environment">已核验 Pod {{step.result.environment.name}} · {{step.result.environment.phase}}</p>
<p v-for="log in step.cleanup" :key="log.id">{{time(log.created)}} · 清理 {{status[log.data.reason]||log.data.reason}}</p>
<p v-for="(e,i) in step.result.events" :key="i">{{e.kind==='tool'?tool(e.name)+' · 第 '+e.batch+' 批 · '+(e.error||'成功')+' '+JSON.stringify(e.args):e.kind==='approval'?'模拟审批 · '+decisions[e.decision]:'工具预算精简'}}</p>
<p>预期终态 {{states[step.case.final]}} · 实际 {{states[step.result.state]??'未验证'}}</p>
<p v-for="r in step.resources" :key="r.id">隔离资源 {{status[r.status]}} <el-button v-if="r.status==='failed'" @click="request('cleanup/'+r.id,{}).then(()=>trial(stepId))">安全重试</el-button></p>
<p v-if="step.result.judge">模型评审 {{step.result.judge.score}} · {{step.result.judge.reason}}</p><p v-if="step.result.judge_error">模型评审不可用</p>
<p v-for="r in step.reviews" :key="r.id">人工评分 {{r.data.score}} · {{r.data.reason}} · {{time(r.created)}}</p>
<el-input-number v-model="score" :min="0" :max="5"/><el-input v-model="reason" placeholder="评分理由"/><el-button :disabled="!reason" @click="rate">记录人工评分</el-button>
</template></el-dialog>
</section>
</template>
<style scoped>
.metric{display:grid;gap:6px;padding:14px;border:1px solid var(--el-border-color-light);border-radius:12px;background:var(--el-fill-color-blank);color:var(--el-text-color-regular);text-align:left}
.metric strong{font-size:19px;color:var(--el-text-color-primary)}
button.metric{cursor:pointer}button.metric:hover{border-color:var(--el-color-primary)}
.evaluation :deep(.el-table .el-button){white-space:normal;height:auto;text-align:left}
.el-alert,.el-pagination,.el-collapse{margin:10px 0}

header{display:flex;align-items:center;justify-content:space-between;gap:12px;flex-wrap:wrap}
.evaluation{max-width:1150px;margin:auto;overflow-wrap:anywhere}.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(300px,100%),1fr));gap:14px;margin:18px 0}.row,nav{display:flex;align-items:center;gap:10px;flex-wrap:wrap;padding:12px 0}.row{border-bottom:1px solid var(--el-border-color-lighter)}.row .el-select,.row .el-input{max-width:300px}.row :deep(.el-button){height:auto;white-space:normal;text-align:left;margin:0}.el-card{border-radius:16px}label{line-height:2}h1{font-size:28px}
</style>
