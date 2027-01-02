<script setup>
import {ref} from 'vue'
import api from '../api/client.js'
import {ElMessage} from 'element-plus'
const props=defineProps({message:Object})
const selected=ref(props.message.feedback?.value),reason=ref(props.message.feedback?.reason||'其他'),note=ref(props.message.feedback?.note||''),open=ref(false),busy=ref(false)
async function send(value){
 if(busy.value)return
 busy.value=true
 try{
 await api.post('/agent/messages/'+props.message.id+'/feedback',{value,reason:reason.value,note:value==='down'?note.value:''})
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
<template #footer><el-button type="primary" :loading="busy" @click="send('down')">提交反馈</el-button></template>
</el-dialog>
</div>
</template>
