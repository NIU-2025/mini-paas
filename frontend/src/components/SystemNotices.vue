<script setup>
import {time} from '../views/admin/logDisplay'
import {ref,onMounted,onUnmounted} from 'vue'
import {ElMessage} from 'element-plus'
import {useRouter} from 'vue-router'
import api from '../api/client'
const data=ref({}), router=useRouter()
let timer
async function load(){
  try{data.value=(await api.get('/admin/logs/notifications')).data}catch{data.value={}}
}
async function readAll(){
  try{await api.post('/admin/logs/notifications/read-all',null,{params:{until:data.value.watermark}})}catch{ElMessage.error('标记已读失败');return}
  await load()
}
async function read(n){
  try{await api.post('/admin/logs/notifications/'+n.id+'/read')}catch{ElMessage.error('标记已读失败')}
  load()
  router.push({path:'/admin/logs',query:{tab:'alerts',alert_id:n.alert_id}})
}
function refresh(){if(!document.hidden)load()}
onMounted(()=>{
  refresh()
  timer=setInterval(refresh,60000)
  document.addEventListener('visibilitychange',refresh)
  window.addEventListener('system-notices-read',refresh)
})
onUnmounted(()=>{
  clearInterval(timer)
  document.removeEventListener('visibilitychange',refresh)
  window.removeEventListener('system-notices-read',refresh)
})
</script>
<template>
  <el-popover trigger="click" title="站内告警" width="310">
    <template #reference><el-badge :value="data.unread" :hidden="!data.unread"><el-button link>通知</el-button></el-badge></template>
    <el-button link @click="router.push({path:'/admin/logs',query:{tab:'alerts',notices:'1'}})">查看全部</el-button>
    <el-button v-if="data.unread"  link type="primary" @click="readAll">全部已读</el-button>
    <div style="max-height:340px;overflow:auto">
      <p v-if="!data.items?.length">{{ data.items?'暂无通知':'通知暂不可用' }}</p>
      <p v-for="n in data.items" :key="n.id"><el-button :type="n.read?'info':'primary'" link @click="read(n)">{{ n.message }}</el-button><br>{{ time(n.created_at) }}</p>
    </div>
  </el-popover>
</template>
