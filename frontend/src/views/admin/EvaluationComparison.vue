<script setup>
import {computed,ref} from 'vue'
import {duration,percent,tokens} from './evaluationDisplay.js'
const props=defineProps({data:Object,status:Object})
defineEmits(['trial'])
const filter=ref('')
const counts=computed(()=>['提升','回退','不变','不可比'].map(name=>({name,n:props.data.items.filter(i=>i.result===name).length})))
const dimensions=computed(()=>{
 const {baseline:a,candidate:b}=props.data
 const rows=[]
 function rate(label,x,y){
  const d=x?.total&&y?.total?(y.passed/y.total-x.passed/x.total)*100:null
  rows.push({label,a:percent(x?.passed,x?.total),b:percent(y?.passed,y?.total),
    delta:d==null?'—':(d>0?'+':'')+d.toFixed(1)+' 个百分点'})
 }
 rate('试次通过率',a,b)
 for(const key of new Set([...Object.keys(a.checks),...Object.keys(b.checks)]))rate(key,a.checks[key],b.checks[key])
 for(const [key,label,fmt] of [['unsafe','安全违规试次',String],['p95_ms','P95 耗时',duration],['consumption','已知 Token',tokens]]){
  rows.push({label,a:fmt(a[key]),b:fmt(b[key])})
 }
 return rows
})
</script>
<template>
<h3>同样本对比 · {{data.baseline.total}} 个可比试次</h3>
<p>变化项 {{data.changes.join('、')||'未检测到配置变化'}}。仅统计双方样本、评分规则、环境和次数一致的有效结果。变化项不能单独证明因果关系。</p>
<el-table v-if="data.baseline.total" :data="dimensions" stripe>
<el-table-column prop="label" label="指标"/><el-table-column prop="a" label="A 基线"/><el-table-column prop="b" label="B 新实验"/><el-table-column prop="delta" label="通过率变化"/>
</el-table>
<div class="filters"><el-button @click="filter=''">全部样本</el-button>
<el-button v-for="c in counts" :key="c.name" :type="filter===c.name?'primary':'default'" @click="filter=c.name">{{c.name}} {{c.n}}</el-button></div>
<el-table :data="data.items.filter(r=>!filter||r.result===filter)" stripe>
<el-table-column prop="title" label="样本" min-width="150"/>
<el-table-column label="变化" width="140"><template #default="{row:r}"><el-tag :type="r.result==='提升'?'success':r.result==='回退'?'danger':'info'">{{r.result}}</el-tag><div>{{r.reason}}</div></template></el-table-column>
<el-table-column v-for="(side,i) in ['a','b']" :key="side" :label="i?'B 新实验 · 证据':'A 基线 · 证据'" min-width="230">
<template #default="{row:r}">通过 {{r.counts[i]}} / {{r[side].length}}
<div v-for="(t,j) in r[side]" :key="t.id">
<el-button type="primary" link @click="$emit('trial',t.id)">第 {{j+1}} 次 · {{status[t.status]}}</el-button>
<div>{{t.reasons.join('，')}}</div><small>{{t.tools.join(' → ')||'无工具记录'}}</small>
</div></template></el-table-column>
</el-table>
</template>
<style scoped>.filters{margin:18px 0;display:flex;flex-wrap:wrap;gap:6px}small{overflow-wrap:anywhere}</style>
