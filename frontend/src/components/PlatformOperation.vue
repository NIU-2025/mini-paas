<script setup>
import { computed } from 'vue'
import { statusLabel } from '../utils/platformOperation'
const props = defineProps({ operation: { type: Object, required: true } })
const preview = computed(() => props.operation.platform_preview)
const status = computed(() => props.operation.platform_status)
</script>
<template>
  <section v-if="preview" class="platform-preview">
    <strong>{{ preview.kind }} · {{ preview.namespace }}/{{ preview.name }}</strong>
    <p v-if="preview.container_name">{{ preview.container_type === 'init' ? '初始化容器' : '容器' }} · {{ preview.container_name }}</p>
    <p v-if="preview.controller">归属 {{ preview.controller.kind }}/{{ preview.controller.name }}</p>
    <p v-if="preview.reason">异常原因 {{ preview.reason }}</p>
    <div v-for="change in preview.changes" :key="change.path" class="change">
      <code>{{ change.label }}</code><span>{{ change.before ?? '未设置' }}</span><b>→</b><strong>{{ change.after }}</strong>
    </div>
    <p v-for="risk in preview.risks" :key="risk" class="risk">{{ risk }}</p>
    <p>预检查{{ preview.preflight }} · {{ operation.operation_id }}</p>
    <p v-if="status">请求 {{ statusLabel(status.request) }} · 实际状态 {{ statusLabel(status.actual) }}</p>
    <p v-if="operation.result_summary">{{ operation.result_summary }}</p>
    <details><summary>核验信息</summary>
      <p>UID {{ preview.uid }} · resourceVersion {{ preview.resource_version }}</p>
      <pre v-if="status?.evidence">{{ JSON.stringify(status.evidence, null, 2) }}</pre>
    </details>
  </section>
</template>
<style scoped>
.platform-preview{overflow-wrap:anywhere;line-height:1.65}
.platform-preview p{margin:5px 0}
.change{display:flex;gap:10px;flex-wrap:wrap;align-items:baseline;background:var(--el-fill-color-light);padding:8px;margin:5px 0;border-radius:6px}
.change strong{color:var(--el-color-primary)}
.risk{color:var(--el-color-danger)}
summary{cursor:pointer;color:var(--text-secondary)}
pre{white-space:pre-wrap}
</style>
