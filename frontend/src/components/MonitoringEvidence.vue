<script setup>
import { ref, computed } from 'vue'
import { getEvents, getLogs } from '../api/monitoring'
import { useSelection } from '../composables/useMonitoring'
import { collectedAt } from '../utils/monitoring'

const props = defineProps({ target: { type: Object, required: true } })
const containers = computed(() => props.target.containers?.map(c => c.name) || [])
const container = ref(containers.value[0])
const tail = ref(100)
const showLogs = ref(Boolean(props.target.component))
const events = useSelection(() => !props.target.component && props.target, getEvents)
const logs = useSelection(() => showLogs.value && [props.target, container.value, tail.value],
  ([target, name, lines], signal) => getLogs(target, name, lines, signal))
</script>

<template>
  <section v-if="!target.component" class="evidence-section">
    <div class="evidence-heading"><div><h3>最近事件</h3><p>按 Kubernetes 返回的事件查看原因和时间。</p></div><el-button text size="small" :loading="events.loading.value" @click="events.refresh">刷新</el-button></div>
    <el-skeleton v-if="events.loading.value" :rows="2" animated />
    <el-alert v-else-if="events.failed.value" title="暂时无法读取事件，请重试" type="warning" :closable="false" />
    <el-table v-else :data="events.result.value?.data || []" empty-text="暂无事件" max-height="320" size="small">
      <el-table-column label="时间" width="158"><template #default="{ row }">{{ collectedAt(row.time) }}</template></el-table-column>
      <el-table-column prop="type" label="类型" width="88" />
      <el-table-column prop="reason" label="原因" min-width="120" />
      <el-table-column prop="message" label="内容" min-width="240" />
    </el-table>
  </section>
  <section v-if="target.component || !target.node" class="evidence-section">
    <div class="toolbar">
      <div><h3>容器日志</h3><p>选择容器与读取行数，按需查看输出。</p></div>
      <el-select v-model="container" style="width: 190px" aria-label="容器">
        <el-option v-for="item in containers" :key="item" :value="item" />
      </el-select>
      <el-select v-model="tail" style="width: 130px" aria-label="日志行数">
        <el-option v-for="n in [50,100,200,500]" :key="n" :label="'最近 ' + n + ' 行'" :value="n" />
      </el-select>
      <el-button :loading="logs.loading.value" @click="showLogs ? logs.refresh() : showLogs = true">{{ showLogs ? '刷新日志' : '读取日志' }}</el-button>
    </div>
    <el-alert v-if="logs.failed.value" title="暂时无法读取此容器日志，请重试" type="warning" :closable="false" />
    <template v-if="logs.result.value">
      <small>已脱敏 · {{ collectedAt(logs.result.value.collected_at) }} {{ logs.result.value.data.truncated ? ' · 仅展示最近部分内容' : '' }}</small>
      <pre>{{ logs.result.value.data.logs || '暂无日志' }}</pre>
    </template>
  </section>
</template>

<style scoped>
section { margin: 20px 0; font-size: 13px; }
.evidence-section { padding:16px; border:1px solid var(--border); border-radius:10px; }
.evidence-heading { display:flex; align-items:flex-start; justify-content:space-between; gap:10px; }
h3 { margin:0; font-size:14px; }
p { margin:6px 0 12px; color:var(--text-secondary); font-size:12px; }
.toolbar { display: flex; flex-wrap: wrap; align-items: center; gap: 10px; margin-bottom: 8px; }
pre { white-space: pre-wrap; overflow-wrap: anywhere; max-height: 350px; overflow: auto; background: #192637; color: #def0fa; padding: 16px; border-radius: 8px; line-height: 1.65; }
</style>
