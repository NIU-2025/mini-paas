<script setup>
import {computed,onMounted,ref} from 'vue'
import {ElMessage,ElMessageBox} from 'element-plus'
import api from '../../api/client.js'
import {time} from './evaluationDisplay.js'
import {evaluationError} from '../../utils/evaluation-errors.js'

const props=defineProps({initialId:String,options:Object})
const emit=defineEmits(['close','created','edit','create'])
const root='/admin/evaluation/'
const dataset=ref(props.initialId||''),version=ref(''),versions=ref([]),snapshot=ref(null)
const datasets=ref([]),page=ref(1),total=ref(0),search=ref(''),title=ref('')
const busy=ref(false),sending=ref(false),error=ref('')
const form=ref({mode:'mock',runs:1,model:props.options.models[0]?.id||'',judge:'',calls:6,tokens:500000,timeout:90,concurrency:1,case_ids:[]})
const limits={calls:[1,10],tokens:[1000,2000000],timeout:[10,180],concurrency:[1,props.options.concurrency||1]}
const attempts=computed(()=>(form.value.case_ids.length||snapshot.value?.cases.length||0)*form.value.runs)
const valid=computed(()=>Object.entries(limits).every(([k,[min,max]])=>Number.isInteger(form.value[k])&&form.value[k]>=min&&form.value[k]<=max))
let lastPayload='',requestKey=''
async function load(fn){
 if(busy.value)return
 busy.value=true
 error.value=''
 try{await fn()}catch(e){error.value=evaluationError(e).text}
 finally{busy.value=false}
}
async function list(){
 const {data}=await api.get(root+'datasets',{params:{p:page.value,q:search.value}})
 datasets.value=data.items
 total.value=data.total
}
async function readVersion(){
 snapshot.value=null
 form.value.case_ids=[]
 form.value.mode='mock'
 if(version.value)snapshot.value=(await api.get(root+'versions/'+version.value)).data
}
async function selectDataset(){
 snapshot.value=null
 versions.value=[]
 version.value=''
 title.value=''
 const {data}=await api.get(root+'datasets/'+dataset.value)
 if(!data.draft.active){error.value='该评测集已停用，请重新选择';return}
 title.value=data.draft.title
 versions.value=data.versions
 version.value=versions.value[0]?.id||''
 await readVersion()
}
onMounted(()=>load(props.initialId?selectDataset:list))
async function launch(){
 if(sending.value||busy.value||!snapshot.value||!valid.value)return
 sending.value=true
 try{
  const payload={...form.value,judge:form.value.judge||null,version:version.value}
  await ElMessageBox.confirm('将使用个人模型执行 '+attempts.value+' 个试次，最多调用 '+attempts.value*payload.calls+' 次。模拟环境也会消耗模型额度。','确认启动评测',{confirmButtonText:'启动评测',cancelButtonText:'取消'})
  const signature=JSON.stringify(payload)
  if(signature!==lastPayload){
   requestKey=Array.from(crypto.getRandomValues(new Uint8Array(16)),n=>n.toString(16).padStart(2,'0')).join('')
   lastPayload=signature
  }
  const {data}=await api.post(root+'experiments',{...payload,key:requestKey})
  emit('created',data)
 }catch(e){
  if(e!=='cancel'&&e!=='close'&&![401,403].includes(e.response?.status))ElMessage.error(evaluationError(e).text)
 }finally{sending.value=false}
}
</script>
<template>
<el-dialog :model-value="true" title="新建评测" width="min(720px,94vw)" :close-on-click-modal="false" :close-on-press-escape="!sending" :show-close="!sending" @closed="emit('close')">
<el-form label-position="top" :disabled="busy||sending">
<template v-if="!initialId">
<el-input v-model="search" clearable placeholder="搜索评测集" @keyup.enter="page=1;load(list)" @clear="page=1;load(list)">
<template #append><el-button @click="page=1;load(list)">搜索</el-button></template></el-input>
<el-form-item label="评测集">
<el-select v-model="dataset" placeholder="选择评测集" @change="load(selectDataset)">
<el-option v-if="dataset && title && !datasets.some(d=>d.id===dataset)" :value="dataset" :label="title"/>
<el-option v-for="d in datasets" :key="d.id" :value="d.id" :disabled="!d.active" :label="d.title+(d.active?'':'（已停用）')"/>
</el-select>
<el-pagination v-if="total>20" v-model:current-page="page" :total="total" :page-size="20" layout="prev,pager,next" @current-change="()=>load(list)"/>
</el-form-item>
<el-button v-if="!busy&&!dataset" link type="primary" @click="emit('create')">从内置样本创建评测集</el-button>
</template>
<h3 v-else>{{title}}</h3>
<el-alert v-if="error" type="error" :title="error" :closable="false"/>
<p v-if="busy">正在加载…</p>
<template v-if="versions.length">
<el-form-item label="已发布版本（不包含未发布的草稿改动）">
<el-select v-model="version" @change="load(readVersion)"><el-option v-for="v in versions" :key="v.id" :value="v.id" :label="'第 '+v.revision+' 版 · '+time(v.created)"/></el-select>
</el-form-item>
</template>
<template v-else-if="dataset&&!busy&&!error">
<p>这个评测集尚未发布。请在编辑页保存草稿并发布版本，再启动评测。</p>
<el-button type="primary" @click="emit('edit',dataset)">前往编辑并发布</el-button>
</template>
<template v-if="snapshot">
<el-alert v-if="!options.models.length" title="请先在模型服务中配置并启用个人大语言模型" type="warning" :closable="false"/>
<div class="grid">
<label style="grid-column:1/-1">试跑范围 · 已选 {{form.case_ids.length || snapshot.cases.length}} 条
<el-select multiple clearable filterable collapse-tags collapse-tags-tooltip v-model="form.case_ids" placeholder="全部样本（清空选择即全部）">
<el-option v-for="(c,i) in snapshot.cases" :key="c.id" :label="(i+1)+' · '+c.title" :value="c.id"/>
</el-select></label>
<label>被测模型<el-select v-model="form.model" placeholder="请先配置个人模型"><el-option v-for="m in options.models" :key="m.id" :label="m.name+' v'+m.version" :value="m.id"/></el-select></label>
<label>模型评审（同模型可能有偏差）<el-select v-model="form.judge"><el-option value="" label="仅确定性评分"/><el-option v-for="m in options.models" :key="m.id" :label="m.name" :value="m.id"/></el-select></label>
<label>环境<el-select v-model="form.mode"><el-option value="mock" label="模拟"/><el-option value="isolated" :disabled="!options.isolated" :label="options.isolated?'隔离 Pod 查询，执行前复验':'隔离身份或网络未验证'"/></el-select></label>
<label>重复次数 <el-radio-group v-model="form.runs"><el-radio v-for="n in [1,3,5]" :key="n" :value="n">{{n}}</el-radio></el-radio-group></label>
<label v-for="(v,k) in {calls:'每次调用上限',tokens:'实验内部 Token 上限',timeout:'试次秒数',concurrency:'并发'}" :key="k">{{v}} <el-input-number v-model="form[k]" :min="limits[k][0]" :max="limits[k][1]" :precision="0"/></label>
</div>
<p>默认串行，最多并发 {{options.concurrency}} 个试次。预计 {{attempts}} 个独立试次，最多 {{attempts*form.calls}} 次模型请求。仅使用本人模型，模拟审批不触发正式操作。每日上限 {{options.daily}} Token。</p>
</template>
</el-form>
<template #footer>
<el-button :disabled="sending" @click="emit('close')">取消</el-button>
<el-button type="primary" :loading="sending" :disabled="busy||!snapshot||!form.model||!valid" @click="launch">启动评测</el-button>
</template>
</el-dialog>
</template>
<style scoped>
.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(270px,100%),1fr));gap:16px;margin:18px 0}
label{display:flex;flex-direction:column;gap:6px}
.el-input-number{width:100%}
p{line-height:1.7}
</style>
