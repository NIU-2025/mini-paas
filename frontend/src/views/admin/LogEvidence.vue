<script setup>
import {state,time,elapsed,span,metric} from './logDisplay'
defineProps({m:Object,status:String,limit:Number})
</script>
<template>
<section v-if="m" class="evidence">
  <strong>{{ m.display || m.object }}</strong> · {{ metric(m) }}
  <el-tag v-if="status" size="small">{{ state(status) }}</el-tag>
  <el-progress v-if="m.unit==='%'&&m.value!=null" :percentage="Math.min(100,Math.max(0,m.value))" :show-text="false"/>
  <p v-if="m.succeeded!=null">成功 {{ m.succeeded }} 次 · 失败 {{ m.failed }} 次 <span v-if="m.partial!=null">· 部分完成 {{ m.partial }} 次</span></p>
  <p v-if="limit>1&&m.streak!=null">连续失败 {{ m.streak }} / {{ limit }} 次</p>
  <p v-if="m.duration_seconds">持续 {{ span(m.duration_seconds) }}</p>
  <p v-if="m.ready!=null">{{ m.namespace }} / {{ m.controller }} · 节点 {{ m.node }} · {{ m.ready?'已就绪':'未就绪' }}</p>
  <p v-if="m.job_name">{{ m.job_name }} · {{ state(m.terminal) }}</p>
  <p v-if="m.owner">所属用户 {{ m.owner }}</p>
  <p v-if="m.http_status">HTTP {{ m.http_status }}</p>
  <p v-if="m.error||m.reason||m.stage">检测依据 · {{ m.error || m.reason || m.stage }}</p>
  <small>{{ m.source || '检测记录' }} · {{ time(m.sample_at) }} · {{ elapsed(m.duration_ms) }}</small>
</section>
<p v-else>没有可用的检测证据</p>
</template>
<style scoped>.evidence{padding:15px;background:var(--el-fill-color-light);border-radius:10px;margin:10px 0}.evidence small{color:var(--el-text-color-secondary)}.el-progress{margin-top:12px}</style>