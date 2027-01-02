<script setup>
import {ref} from 'vue'
import api from '../api/client.js'
import {ElMessage} from 'element-plus'
const props=defineProps({message:Object,question:String})
const excerpt=ref(props.message.feedback?.excerpt||'')
const share=ref(!!excerpt.value)
function fill(){
 const q=props.question||''
 excerpt.value=q.length>600?q.slice(0,390)+'…'+q.slice(-200):q
}
const selected=ref(props.message.feedback?.value),reason=ref(props.message.feedback?.reason||'其他'),note=ref(props.message.feedback?.note||''),open=ref(false),busy=ref(false)
async function send(value){
 if(busy.value)return
 busy.value=true
 try{
 await api.post('/agent/messages/'+props.message.id+'/feedback',{value,excerpt:value==='down'&&share.value?excerpt.value:'',reason:reason.value,note:value==='down'?note.value:''})
 selected.value=value==='withdraw'?null:value
 open.value=false
 ElMessage.success(selected.value?'感谢反馈':'已撤回')
 }catch{ElMessage.error('反馈未保存，请刷新后重试')}finally{busy.value=false}
}
</script>
<template>
<div>
<el-button text size="small" :type="selected==='up'?'primary':''" @click="send('up')">有帮助</el-button>
<el-button text size="small" :type="selected==='down'?'danger':''" @click="open=true">不满意</el-button>
<el-button text size="small" v-if="selected" @click="send('withdraw')">撤回</el-button>
<el-dialog v-model="open" title="哪里需要改进？" append-to-body width="min(420px,92vw)">
<el-radio-group v-model="reason"><el-radio v-for="r in ['回答错误','不完整','未解决','操作未完成','耗时','其他']" :key="r" :value="r">{{r}}</el-radio></el-radio-group>
<el-input v-model="note" type="textarea" maxlength="300" placeholder="选填，请勿提供密钥、个人信息或原始日志"/>
<el-checkbox v-model="share">允许管理员将以下问题摘录用于评测</el-checkbox>
<template v-if="share">
<p>仅分享下方文字。长问题保留首尾，请先删除账号、密钥等敏感内容。审核入库后的样本独立保存。</p>
<el-button v-if="question" link type="primary" @click="fill">填入本轮问题并编辑</el-button>
<el-input v-model="excerpt" type="textarea" :rows="4" maxlength="600" show-word-limit placeholder="请保留目标、关键条件和遇到的问题"/>
</template>
<template #footer><el-button type="primary" :loading="busy" @click="send('down')">提交反馈</el-button></template>
</el-dialog>
</div>
</template>
