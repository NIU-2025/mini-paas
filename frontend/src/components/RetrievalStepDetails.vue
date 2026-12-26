<script setup>
import { computed, ref } from 'vue'
import { columns, cell, score, snapshot } from '../utils/retrieval'

const props = defineProps({ step: { type:Object, required:true } })
const expanded = ref(false)
const data = computed(() => snapshot(props.step))
const partial = computed(() => props.step.details_state === 'partial')
const fields = computed(() => columns(props.step.stage_code, partial.value))
const rows = computed(() => data.value?.candidates?.slice(0, expanded.value ? 20 : 5) || [])
const labels = {
  top_k:'Top K', threshold:'阈值', returned_count:'数据库返回', accepted_count:'有效结果',
  input_count:'输入', unique_count:'去重后', output_count:'输出', authorized_count:'二次授权后'
}
</script>
<template>
  <section v-if="data" class="retrieval" aria-label="检索明细">
    <div class="metrics">
      <template v-for="(label,key) in labels" :key="key">
        <span v-if="data[key] != null">{{ label }} <b>{{ key === 'threshold' ? score(data[key]) : data[key] }}</b></span>
      </template>
      <span v-if="step.stage_code === 'reranker'">模型 {{ data.model || '未记录' }}</span>
    </div>
    <p v-if="partial">部分信息不可展示 · 当前可见 {{ data.visible_count }} 条</p>
    <p v-else-if="data.recorded_count != null">
      展示 {{ rows.length }} / 已记录 {{ data.recorded_count }} / 实际总数 {{ data.total_count }}
      <span v-if="data.truncated"> · 明细已截断</span>
    </p>
    <div v-if="rows.length" class="scroll" tabindex="0" role="region" aria-label="文档与片段">
      <table>
        <thead><tr><th>文档 / 版本 / 片段</th><th v-for="[key,label] in fields" :key="key">{{ label }}</th></tr></thead>
        <tbody>
          <tr v-for="(row,index) in rows" :key="index">
            <td>
              <details>
                <summary :title="row.title">{{ row.title }}</summary>
                <div>{{ row.title }}</div><small>UID {{ row.chunk_uid }}</small>
              </details>
              <small>版本 {{ row.version_number }} · 片段 {{ row.chunk_index }}</small>
            </td>
            <td v-for="[key] in fields" :key="key">{{ cell(row,key) }}</td>
          </tr>
        </tbody>
      </table>
    </div>
    <el-button v-if="data.candidates?.length > 5" link type="primary" :aria-expanded="expanded" @click="expanded = !expanded">
      {{ expanded ? '收起' : '展开其余 ' + (data.candidates.length - 5) + ' 条' }}
    </el-button>
  </section>
</template>
<style scoped>
.retrieval { margin:8px 0; padding:12px; background:var(--el-fill-color-lighter); border-radius:8px; font-variant-numeric:tabular-nums }
.metrics { display:flex; flex-wrap:wrap; gap:6px 18px; overflow-wrap:anywhere }
.scroll { overflow-x:auto }
table { width:100%; border-collapse:collapse; white-space:nowrap; text-align:right }
th,td { padding:7px; border-bottom:1px solid var(--el-border-color-lighter) }
th:first-child,td:first-child { text-align:left; white-space:normal; overflow-wrap:anywhere; min-width:135px; max-width:220px }
summary { cursor:pointer; white-space:nowrap; overflow:hidden; text-overflow:ellipsis; max-width:min(210px,52vw) }
small { color:var(--el-text-color-secondary) }
</style>
