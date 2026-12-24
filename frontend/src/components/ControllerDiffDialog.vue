<script setup>
import { computed, ref, watch } from 'vue'
import { displayValue, inlineParts, lineDiff, valueType } from '../utils/controller-diff'

const props = defineProps({ modelValue: Boolean, target: Object, preview: Object, saving: Boolean })
const emit = defineEmits(['update:modelValue', 'save'])
const mode = ref('changes')
watch(() => props.modelValue, open => { if (open) mode.value = 'changes' })
const rows = computed(() => (props.preview?.changes || []).map(change => {
  const before = displayValue(change.before_present, change.before)
  const after = displayValue(change.after_present, change.after)
  return { ...change, beforeText: before, afterText: after, parts: inlineParts(before, after),
    long: Math.max(before.length, after.length) > 300 || before.includes('\n') || after.includes('\n') }
}))
const full = computed(() => mode.value === 'yaml' ? lineDiff(props.preview?.before_yaml || '', props.preview?.yaml || '') : [])
const coarseAlignment = computed(() => ((props.preview?.before_yaml || '').split('\n').length * (props.preview?.yaml || '').split('\n').length) > 1000000)
const typeLabel = { add: '新增', remove: '删除', modify: '修改', order: '顺序变化' }
</script>

<template>
  <el-dialog :model-value="modelValue" width="min(1180px, 96vw)" align-center append-to-body
    :close-on-click-modal="!saving" :close-on-press-escape="!saving" :show-close="!saving"
    @update:model-value="emit('update:modelValue', $event)">
    <template #header><div class="heading"><strong>检查和预览差异</strong><span>{{ target?.kind }} · {{ target?.namespace }} / {{ target?.name }} · 检查通过 · {{ rows.length }} 项语义变更</span></div></template>
    <div class="preview-body">
      <p class="note">实际提交使用 Kubernetes JSON Patch；列表可能整体替换。YAML 注释仅供编辑展示，不会作为 Kubernetes 对象字段保存。</p>
      <el-radio-group v-model="mode" aria-label="预览方式"><el-radio-button value="changes">仅看变更</el-radio-button><el-radio-button value="yaml">完整 YAML 对比</el-radio-button></el-radio-group>
      <template v-if="mode === 'changes'">
        <p v-if="!rows.length" class="note">无配置变更（无语义变更）；格式差异可在完整 YAML 中查看。</p>
        <article v-for="(row, i) in rows" :key="i" class="change">
          <div class="change-title"><el-tag size="small">{{ typeLabel[row.type] }}</el-tag><strong>{{ row.label ? row.label + ' → ' : '' }}{{ row.path.split('/').at(-1) }}</strong></div>
          <code class="path">{{ row.path }}</code>
          <code v-if="row.after_path !== row.path" class="path">修改后路径：{{ row.after_path }}</code>
          <details :open="!row.long"><summary>{{ row.long ? '展开完整原值与新值' : '字段值' }}</summary>
            <div class="values"><div class="before"><b>修改前（{{ valueType(row.before_present, row.before) }}）</b><pre v-if="row.type === 'modify'">{{ row.parts[0][0] }}<mark>{{ row.parts[0][1] }}</mark>{{ row.parts[0][2] }}</pre><pre v-else>{{ row.beforeText }}</pre></div>
              <div class="after"><b>修改后（{{ valueType(row.after_present, row.after) }}）</b><pre v-if="row.type === 'modify'">{{ row.parts[1][0] }}<mark>{{ row.parts[1][1] }}</mark>{{ row.parts[1][2] }}</pre><pre v-else>{{ row.afterText }}</pre></div></div>
          </details>
        </article>
      </template>
      <p v-if="mode === 'yaml' && coarseAlignment" class="note">内容较长，逐行显示完整文本；插入和删除可能使后续行按行号对齐而非按内容对齐。</p>
      <div v-if="mode === 'yaml'" class="yaml-table" role="region" aria-label="完整 YAML 对比" tabindex="0">
        <div class="yaml-head"><b>修改前</b><b>修改后</b></div>
        <div v-for="(row, i) in full" :key="i" class="yaml-row" :class="row.type">
          <div><span class="line-no">{{ row.leftNo }}</span><span class="line-mark">{{ row.type === 'change' && row.leftNo ? '−' : '' }}</span><code>{{ row.left ?? '' }}</code></div><div><span class="line-no">{{ row.rightNo }}</span><span class="line-mark">{{ row.type === 'change' && row.rightNo ? '+' : '' }}</span><code>{{ row.right ?? '' }}</code></div>
        </div>
      </div>
    </div>
    <template #footer><el-button :disabled="saving" @click="emit('update:modelValue', false)">返回编辑</el-button><el-button type="primary" :loading="saving" :disabled="!rows.length" @click="emit('save')">确认保存</el-button></template>
  </el-dialog>
</template>

<style scoped>
.heading{display:flex;flex-direction:column;gap:6px}.heading span,.note{font-size:13px;color:var(--text-secondary);line-height:1.6}.preview-body{max-height:65vh;overflow:auto}.change{margin-top:12px;border:1px solid var(--border);border-radius:9px;padding:12px}.change-title{display:flex;gap:8px;align-items:center;overflow-wrap:anywhere}.path{display:block;overflow-wrap:anywhere;margin:8px 0;font-size:12px;color:var(--text-secondary)}summary{cursor:pointer;font-size:12px}.values,.yaml-head,.yaml-row{display:grid;grid-template-columns:1fr 1fr;gap:1px}.values>div{padding:10px;min-width:0}.before{background:#fff1f0}.after{background:#effaf2}pre{white-space:pre-wrap;overflow-wrap:anywhere;margin:6px 0;font-family:var(--font-mono);font-size:12px}mark{background:#ffca8c;color:inherit}.yaml-table{margin-top:12px;overflow:auto;border:1px solid var(--border);font-family:var(--font-mono);font-size:12px}.yaml-head{position:sticky;top:0;background:#fff;z-index:1}.yaml-head b{padding:8px}.yaml-row>div{display:flex;min-width:0;white-space:pre-wrap;overflow-wrap:anywhere}.yaml-row.change>div:first-child{background:#fff1f0}.yaml-row.change>div:last-child{background:#effaf2}.line-no{flex:0 0 45px;color:#758197;text-align:right;padding-right:10px;user-select:none}.line-mark{flex:0 0 14px;user-select:none}.yaml-row code{white-space:pre-wrap;overflow-wrap:anywhere}.yaml-row.change{margin:0;padding:0;border:0;border-radius:0}@media(max-width:767px){.values{grid-template-columns:1fr}.yaml-head{display:none}.yaml-row{grid-template-columns:1fr}.yaml-row>div:first-child:before{content:'前';color:#a33}.yaml-row>div:last-child:before{content:'后';color:#286b3a}}
</style>
