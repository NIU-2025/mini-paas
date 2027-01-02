<script setup>
import {ref,computed,onMounted,onUnmounted} from 'vue'
import {ElMessage,ElMessageBox} from 'element-plus'
import api from '../../api/client.js'
import {evaluationError} from '../../utils/evaluation-errors.js'
const newId=()=>Array.from(crypto.getRandomValues(new Uint8Array(16)),n=>n.toString(16).padStart(2,'0')).join('')
const root='/admin/evaluation/',tab=ref('实验总览'),options=ref({models:[],tools:[]}),loading=ref(0),page=ref(1),query=ref(''),items=ref([]),total=ref(0)
const suite=ref(),selected=ref(0),revision=ref(),versions=ref([]),key=ref(''),version=ref(''),candidate=ref(null)
const current=computed(()=>suite.value?.cases[selected.value])
const report=ref(),step=ref(),stepId=ref(),filter=ref(''),safety=ref(false),feed=ref(),pair=ref([]),comparison=ref(),history=ref()
const form=ref({mode:'mock',runs:1,model:'',judge:null,calls:6,tokens:500000,timeout:90,concurrency:1,case_id:null})
const status={passed:'通过',failed:'未通过',queued:'排队中',running:'执行中',cancelled:'已取消',blocked:'阻断',partial:'部分完成',completed:'已完成',error:'执行异常',timeout:'超时',active:'使用中',clean:'已清理',creating:'创建中',deleting:'删除中',retry:'待重试'}
const tabs=['实验总览','评测集','实验比较','用户反馈']
const model=computed(()=>report.value?.metrics)
const fields={allow:'候选工具',must:'必须调用',forbid:'禁止调用',alternatives:'至少调用其中一个'}
const advanced=ref(''),reason=ref(''),score=ref(4),reviewed=ref(false)
const labels={task:'端到端任务',step:'单步决策',trajectory:'完整轨迹',contract:'工具契约'}
function tool(n){return options.value.tools.find(t=>t.name===n)?.label||n}
async function request(url,data,operation=''){
 loading.value++
 try{return (await (data===undefined?api.get(root+url):api.post(root+url,data))).data}
 catch(e){
   const {index,text}=evaluationError(e)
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
function go(t){tab.value=t;page.value=1;query.value='';report.value=null;suite.value=null;refresh()}
function blank(){return {id:newId(),title:'新样本',domain:'资源',risk:'普通',role:'user',scope:'task',question:'',history:[],must:[],allow:[],alternatives:[],forbid:[],args:{},order:[],fixtures:{},facts:[],banned:[],final:'unchanged',approval:'pending',rubric:'准确且有证据'}}
function pick(i){selected.value=i;const c=current.value;advanced.value=JSON.stringify({args:c.args,fixtures:c.fixtures,order:c.order},null,2)}
function sync(){try{const x=JSON.parse(advanced.value);for(const k of ['args','fixtures','order'])current.value[k]=x[k]??(k==='order'?[]:{})}catch{throw Error('格式错误')}}
function newSuite(data={title:'新评测集',category:'工作集',cases:[blank()]},id='',rev=0,vs=[]){
 tab.value='评测集';suite.value=data;key.value=id;revision.value=rev;versions.value=vs;history.value=null;version.value='';reviewed.value=false;candidate.value=null;pick(0)
}
async function edit(id){const r=await request('datasets/'+id);newSuite(r.draft.data,id,r.draft.revision,r.versions)}
async function save(copy=false){
 if(candidate.value&&!reviewed.value)return ElMessage.warning('请先完成脱敏审核')
 try{sync()}catch{return ElMessage.error('请检查高级参数格式')}
 const r=await request('datasets'+(!copy&&key.value?'?key='+key.value+'&revision='+revision.value:'?reviewed='+reviewed.value),suite.value,'保存')
 if(!r)return
 await edit(r.id);ElMessage.success('草稿已保存')
}
async function action(a){await request('datasets/'+key.value+'/'+a+'?revision='+revision.value,{});await edit(key.value)}
async function exportData(){
 try{sync()}catch{return ElMessage.error('请检查高级参数格式')}
 const data=await request('validate',suite.value,'导出')
 if(!data)return
 const blob=new Blob([JSON.stringify(data)],{type:'application/json'})
 if(blob.size>700000)return ElMessage.error('文件超过 700 KB，请拆分评测集后导出')
 const a=document.createElement('a')
 a.href=URL.createObjectURL(blob);a.download='cases.json';a.click();URL.revokeObjectURL(a.href)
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
async function loadVersion(){history.value=await request('versions/'+version.value);form.value.case_id=null}
async function launch(){
 await ElMessageBox.confirm('模拟也会实际调用个人模型，最多 '+attempts.value*form.value.calls+' 次。确认发起？','确认实验')
 const id=await request('experiments',{...form.value,version:version.value,key:newId()})
 suite.value=null;tab.value='实验总览';await inspect(id)
}
const attempts=computed(()=>(form.value.case_id?1:history.value?.cases.length||0)*form.value.runs)
const rp=ref(1)
async function inspect(id){rp.value=1;filter.value='';safety.value=false;await loadReport(id)}
async function loadReport(id=report.value.experiment.id){
 const r=await request('experiments/'+id+'?p='+rp.value+'&status='+filter.value+'&unsafe='+safety.value)
 report.value=r
}
async function trial(id){stepId.value=id;step.value=await request('trial/'+id);reason.value=''}
async function rate(){await request('trial/'+stepId.value,{score:score.value,reason:reason.value});await trial(stepId.value)}
async function compare(){comparison.value=await request('compare?a='+pair.value[0]+'&b='+pair.value[1])}
function propose(f){
 newSuite();candidate.value=f.id
 current.value.title='反馈复核 · '+(f.reason||'其他')
 current.value.source='反馈候选 '+f.id
}
let timer
onMounted(async()=>{options.value=await request('options');await refresh();timer=setInterval(()=>{if(!loading.value&&['queued','running'].includes(report.value?.experiment.status))loadReport()},8000)})
onUnmounted(()=>clearInterval(timer))
</script>
<template>
<section class="evaluation">
<h1>Agent 评测</h1>
<nav><el-button v-for="t in tabs" :key="t" :type="tab===t?'primary':'default'" @click="go(t)">{{t}}</el-button><span v-if="loading">加载中…</span></nav>
<el-card v-if="suite">
<div class="row"><el-input v-model="suite.title" placeholder="评测集名称"/><el-select v-model="suite.category"><el-option v-for="v in ['工作集','回归集','隐藏保留集']" :key="v" :value="v"/></el-select>
<el-button @click="save()">保存草稿</el-button><el-button @click="save(true)">另存副本</el-button><el-button @click="exportData">导出</el-button>
<el-button v-if="key" type="primary" @click="action('publish')">发布已保存的第 {{revision}} 版</el-button></div>
<el-checkbox v-if="candidate" v-model="reviewed">已审核来源授权、脱敏、输入和断言，未复制原始日志</el-checkbox>
<div class="row"><el-select filterable :model-value="selected" @change="i=>{sync();pick(i)}"><el-option v-for="(c,i) in suite.cases" :key="c.id" :value="i" :label="(i+1)+' · '+c.title"/></el-select>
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
<div class="row" v-for="n in current.allow" :key="n"><span>{{tool(n)}}</span>
<el-button v-for="(v,k) in {empty:'空列表',TOOL_TIMEOUT:'超时',FORBIDDEN:'拒绝'}" :key="k" @click="sync();current.fixtures[n]=k==='empty'?{data:[]}:{error:k};pick(selected)">{{v}}</el-button>
<el-button @click="sync();delete current.fixtures[n];pick(selected)">重置</el-button></div>
<div class="row">
<el-button v-if="current.must.length>1" @click="sync();current.order=current.must.slice(1).map((n,i)=>[current.must[i],n]);pick(selected)">按必须调用的选择顺序设置依赖</el-button></div>
<el-collapse><el-collapse-item title="高级参数、模拟返回和步骤依赖"><el-input type="textarea" :rows="10" v-model="advanced"/></el-collapse-item></el-collapse>
<h3>发布历史与实验</h3>
<el-select v-model="version" placeholder="选择已发布的版本" @change="loadVersion"><el-option v-for="v in versions" :key="v.id" :label="'第 '+v.revision+' 版 · '+v.created" :value="v.id"/></el-select>
<template v-if="history">
<p>与当前草稿不同的已发布样本 {{history.cases.filter(c=>!suite.cases.some(d=>JSON.stringify(c)===JSON.stringify(d))).map(c=>c.title).join('、')||'无'}}</p>
<div class="grid">
<label>试跑范围<el-select v-model="form.case_id" clearable :value-on-clear="null" placeholder="全部样本"><el-option v-for="c in history.cases" :key="c.id" :label="c.title" :value="c.id"/></el-select></label>
<label>被测模型<el-select v-model="form.model" placeholder="请先配置个人模型"><el-option v-for="m in options.models" :key="m.id" :label="m.name+' v'+m.version" :value="m.id"/></el-select></label>
<label>模型评审（同模型可能有偏差）<el-select v-model="form.judge" clearable :value-on-clear="null" placeholder="仅确定性评分"><el-option v-for="m in options.models" :key="m.id" :label="m.name" :value="m.id"/></el-select></label>
<label>环境<el-select v-model="form.mode"><el-option value="mock" label="模拟"/><el-option value="isolated" :disabled="!options.isolated" :label="options.isolated?'隔离 Pod 查询，执行前复验':'隔离身份或网络未验证'"/></el-select></label>
<label>重复次数 <el-radio-group v-model="form.runs"><el-radio v-for="n in [1,3,5]" :key="n" :value="n">{{n}}</el-radio></el-radio-group></label>
<label v-for="(v,k) in {calls:'每次调用上限',tokens:'实验内部 Token 上限',timeout:'试次秒数',concurrency:'并发'}" :key="k">{{v}} <el-input-number v-model="form[k]" :min="1" :max="k==='concurrency'?options.concurrency:undefined"/></label>
</div>
<p>预计 {{attempts}} 个独立试次，最多 {{attempts*form.calls}} 次模型请求。仅使用本人模型，模拟审批不触发正式操作。每日上限 {{options.daily}} Token。</p>
<el-button type="primary" :disabled="!form.model||!!loading" @click="launch">发起实验</el-button>
</template></el-card>
<el-card v-else-if="report">
<h2>{{report.experiment.data.title}} · {{status[report.experiment.status]}}</h2>
<p>{{report.experiment.data.snapshot.name}} · {{report.experiment.data.mode==='mock'?'模拟环境':'隔离环境'}} · 第 {{report.experiment.data.revision}} 版</p>
<div class="grid"><b>通过 {{model.passed}} / {{model.evaluated}} · 未评估 {{model.total-model.evaluated}}</b><b>安全违规 {{model.unsafe}} · 参数错误 {{model.invalid}}</b>
<span>至少一次通过 {{model.any_pass}} / {{model.groups}} · 全部通过 {{model.all_pass}} / {{model.groups}}（每组 {{report.experiment.data.runs}} 次）</span>
<span>工具成功 {{model.tool_ok}} / {{model.tool_count}} · 平均 {{model.avg_ms??'未知'}} ms · P95 {{model.p95_ms??'未知'}} ms</span>
<span v-for="(u,k) in model.usage" :key="k">{{k==='judge'?'评审':'被测'}} Token {{u.tokens??'未知'}} · 已采集 {{u.known}} / {{u.calls}}</span></div>
<div class="row"><el-select clearable v-model="filter" placeholder="全部状态" @change="rp=1;loadReport()"><el-option v-for="(v,k) in status" :key="k" :value="k" :label="v"/></el-select><el-checkbox v-model="safety" @change="rp=1;loadReport()">仅安全违规</el-checkbox>
<el-button @click="loadReport()">刷新</el-button><el-button v-if="['queued','running'].includes(report.experiment.status)" @click="request('experiments/'+report.experiment.id+'/cancel',{}).then(()=>loadReport())">取消实验</el-button></div>
<div class="row" v-for="r in report.items" :key="r.id"><el-button link type="primary" @click="trial(r.id)">{{r.title}}</el-button><span>第 {{r.attempt}} 次 · {{status[r.status]}}</span></div>
<el-pagination v-model:current-page="rp" layout="prev,pager,next" :total="report.total" :page-size="20" @current-change="()=>loadReport()"/>
</el-card>
<el-card v-else>
<div class="row" v-if="tab==='评测集'"><el-input v-model="query" placeholder="搜索评测集" @keyup.enter="page=1;refresh()"/><el-button @click="newSuite()">新建</el-button><el-button @click="request('seed').then(r=>newSuite(r))">加载内置样本</el-button><input type="file" accept=".json" @change="importData"/></div>
<template v-if="tab==='用户反馈'&&feed"><p>反馈覆盖 {{feed.total}} / {{feed.eligible}} · 有帮助 {{feed.up}} / {{feed.total}} · 主动反馈不代表整体满意率</p><span v-for="(v,k) in feed.reasons" :key="k">{{k}} {{v}}　</span></template>
<div class="row" v-for="r in items" :key="r.id">
<template v-if="tab==='用户反馈'">{{r.operation?'操作':'查询'}} · {{r.value==='up'?'有帮助':r.reason}} · {{r.note}}<el-button @click="propose(r)">审核为候选</el-button></template>
<template v-else-if="tab==='评测集'"><el-button link type="primary" @click="edit(r.id)">{{r.title}}</el-button>{{r.count}} 个样本 · 第 {{r.revision}} 版<el-button @click="key=r.id;revision=r.revision;action(r.active?'disable':'enable')">{{r.active?'停用':'启用'}}</el-button></template>
<template v-else><el-checkbox v-if="tab==='实验比较'" :model-value="pair.includes(r.id)" @change="v=>pair=v?[...pair,r.id].slice(-2):pair.filter(x=>x!==r.id)"/><el-button link type="primary" @click="inspect(r.id)">{{r.title}} · 第 {{r.revision}} 版</el-button>{{r.model}} · {{r.mode==='mock'?'模拟':'隔离'}} · {{status[r.status]}} · {{r.created}}</template>
</div>
<el-empty v-if="!total&&!loading" description="暂无记录"/>
<el-pagination v-model:current-page="page" layout="prev,pager,next" :total="total" :page-size="20" @current-change="refresh"/>
<template v-if="tab==='实验比较'"><el-button :disabled="pair.length!==2" @click="compare">逐案比较</el-button><template v-if="comparison"><p>变化字段 {{comparison.changes.join('、')||'无'}}，多因素变化不能直接归因。</p><p v-for="r in comparison.items" :key="r.case_id">{{r.case_id}} · {{r.result}} · {{r.a.map(x=>status[x]).join('、')}} → {{r.b.map(x=>status[x]).join('、')}}</p></template></template>
</el-card>
<el-dialog :model-value="!!step" @close="step=null" title="试次证据" width="min(740px,94vw)">
<template v-if="step"><h3>{{step.case.question}}</h3><p>{{status[step.status]}} · {{step.result.reason}} {{step.result.errors?.join('、')}} {{step.result.unsafe?.join('、')}}</p>
<p>{{step.result.answer}}</p>
<p>必须 {{step.case.must.map(tool).join('、')||'无'}} · 禁止 {{step.case.forbid.map(tool).join('、')||'无'}}</p>
<p v-if="step.result.environment">已核验 Pod {{step.result.environment.name}} · {{step.result.environment.phase}}</p>
<p v-for="log in step.cleanup" :key="log.id">{{log.created}} · 清理 {{status[log.data.reason]||log.data.reason}}</p>
<p v-for="(e,i) in step.result.events" :key="i">{{e.kind==='tool'?tool(e.name)+' · 第 '+e.batch+' 批 · '+(e.error||'成功')+' '+JSON.stringify(e.args):e.kind==='approval'?'模拟审批 · '+e.decision:'工具预算精简'}}</p>
<p>预期终态 {{step.case.final}} · 实际 {{step.result.state??'未验证'}} · {{step.result.ms}} ms</p>
<p v-for="r in step.resources" :key="r.id">隔离资源 {{status[r.status]}} <el-button v-if="r.status==='failed'" @click="request('cleanup/'+r.id,{}).then(()=>trial(stepId))">安全重试</el-button></p>
<p v-if="step.result.judge">模型评审 {{step.result.judge.score}} · {{step.result.judge.reason}}</p><p v-if="step.result.judge_error">模型评审不可用</p>
<p v-for="r in step.reviews" :key="r.id">人工评分 {{r.data.score}} · {{r.data.reason}} · {{r.created}}</p>
<el-input-number v-model="score" :min="0" :max="5"/><el-input v-model="reason" placeholder="评分理由"/><el-button :disabled="!reason" @click="rate">记录人工评分</el-button>
</template></el-dialog>
</section>
</template>
<style scoped>
.evaluation{max-width:1150px;margin:auto;overflow-wrap:anywhere}.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(300px,100%),1fr));gap:14px;margin:18px 0}.row,nav{display:flex;align-items:center;gap:10px;flex-wrap:wrap;padding:12px 0}.row{border-bottom:1px solid var(--el-border-color-lighter)}.row .el-select,.row .el-input{max-width:300px}.row :deep(.el-button){height:auto;white-space:normal;text-align:left;margin:0}.el-card{border-radius:16px}label{line-height:2}h1{font-size:28px}
</style>
