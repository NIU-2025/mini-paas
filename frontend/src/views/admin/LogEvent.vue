<script setup>
import {computed} from 'vue'
import {ElMessage} from 'element-plus'
import {copyText} from '../../utils/clipboard'
import {ids,types,state,elapsed,time,tone} from './logDisplay'
const props=defineProps({row:Object})
defineEmits(['link'])
const b=computed(()=>props.row.business||{})
const sections={
  instance:{cpu_millicores:'CPU (m)',memory_mib:'内存 (MiB)',storage_gib:'存储 (GiB)',image_ref:'镜像',reason:'操作依据'},
  agent:{model_name:'模型',model_kind:'模型类型',version:'版本',attempt:'请求序号',tool:'工具',approval_status:'审批状态'},
  rag:{model_name:'模型',version:'版本',chunk_count:'分块数',phase:'处理阶段',reason:'处理结果'},
  task:{critical:'严重漏洞数',high:'高危漏洞数',image_ref:'镜像',phase:'任务阶段',job_name:'任务名',processed:'处理数量',succeeded:'成功数量',failed:'失败数量'},
  controller:{kind:'控制器类型',controller:'控制器',container:'容器',request:'提交结果',actual:'实际生效状态',approval_status:'审批状态'},
  dependency:{rule_id:'检测规则',pod_name:'Pod',node:'节点',controller:'控制器',reason:'观测结果'},
  authentication:{role_code:'角色',enabled:'启用状态'},general:{reason:'操作类型'}
}
const facts=computed(()=>Object.entries(sections[props.row.detail_kind]||{}).filter(([k])=>b.value[k]!=null))
const technical=computed(()=>Object.entries({id:props.row.id,...Object.fromEntries([...ids,'error_code','exception_type','stage_code','semantic_code','cause_event_id','http_status','actor_user_id','target_user_id'].map(k=>[k,props.row[k]])),method:props.row.attributes?.method,route:props.row.attributes?.route}).filter(([,v])=>v!=null))
async function copy(v){try{await copyText(String(v));ElMessage.success('已复制')}catch{ElMessage.warning('复制失败，请手动选择')}}
</script>
<template>
<div>
  <h2>{{ row.description }}</h2>
  <el-tag :type="tone(row.level)">{{ state(row.level) }}</el-tag>　{{ time(row.occurred_at) }} · {{ elapsed(row.duration_ms) }}
  <h3>{{ types[row.detail_kind] }}</h3>
  <p>操作来源　{{ row.actor?.display_name }}</p>
  <p v-if="row.resource_name">涉及对象　{{ row.resource_name }} {{ row.name_source==='lookup'?'（当前名称）':'' }}</p>
  <p v-if="b.owner">所属或目标账号　{{ b.owner }}</p>
  <p v-if="row.run_status">助手运行　{{ state(row.run_status) }}</p>
  <p v-if="row.namespace">命名空间　{{ row.namespace }}</p>
  <p v-if="row.dependency">依赖服务　{{ row.dependency }}</p>
  <p v-if="b.current!=null">状态变化　{{ state(b.previous) }} → {{ state(b.current) }}</p>
  <p v-for="[k,label] in facts" :key="k">{{ label }}　{{ state(b[k]) }}</p>
  <p v-for="(change,i) in b.changes" :key="i">{{ change.container }} {{ change.label }}　{{ change.before??'—' }} → {{ change.after??'—' }}</p>
  <p v-if="row.detail_kind==='authentication'&&row.http_status===401">身份认证未通过。单次拒绝无法证明服务中断。</p>
  <p v-if="!row.semantic_code">历史记录仅展示可核实的信息。</p>
  <section v-if="row.diagnostic">
    <h3>失败位置与已确认事实</h3>{{ row.event_title }} · {{ row.diagnostic.confirmed_facts.join(' · ') }}
    <template v-if="row.diagnostic.possible_causes.length"><h3>可能原因</h3>{{ row.diagnostic.possible_causes.join('；') }}</template>
    <h3>建议检查</h3>{{ row.diagnostic.suggested_checks.join('；') }}
  </section>
  <details><summary>技术排查与关联标识</summary>
    <p v-for="[k,v] in technical" :key="k"><b>{{ k }}</b>　{{ v }}
      <el-button link @click="copy(v)">复制</el-button>
      <el-button v-if="ids.includes(k)" link type="primary" @click="$emit('link',k,v)">关联查询</el-button>
    </p>
  </details>
</div>
</template>
<style scoped>details{margin:20px 0;cursor:pointer}section{padding:10px 16px;background:var(--el-fill-color-light);border-radius:10px}p{margin:10px 0}</style>