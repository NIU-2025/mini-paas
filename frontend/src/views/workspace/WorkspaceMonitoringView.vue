<script setup>
import { getWorkspaceMonitoring } from '../../api/monitoring'
import { useMonitoring } from '../../composables/useMonitoring'
import { formatCpu, formatMemory } from '../../utils/monitoring'
import MonitoringPods from '../../components/MonitoringPods.vue'
const { data, loading, error, lastSuccess, refresh } = useMonitoring(getWorkspaceMonitoring)
</script>
<template><main><p><router-link to="/">返回首页</router-link></p><h1>我的工作空间</h1><el-button :loading="loading" @click="refresh">手动刷新</el-button><p>每 30 秒刷新 · 最后成功采集：{{ lastSuccess || '尚无' }}</p><el-alert v-if="error" title="刷新失败，当前展示上一次成功数据" type="error" :closable="false" /><template v-if="data"><el-alert v-if="!data.namespace_exists" title="工作空间尚不存在，请联系管理员" type="warning" :closable="false" /><el-alert v-else-if="!data.metrics_available || !data.metrics_complete" title="部分实际使用量暂无指标" type="warning" :closable="false" /><el-card><p>用户：{{ data.username }}　 Namespace：{{ data.namespace_name }}　 初始化状态：{{ data.namespace_status }}</p><p>Pod 总数：{{ data.pod_count }}　 Running：{{ data.running_pod_count }}　 Pending：{{ data.pending_pod_count }}　 Failed：{{ data.failed_pod_count }}</p><p>CPU Requests：{{ formatCpu(data.cpu_requests_millicores) }}　 CPU Usage：{{ formatCpu(data.cpu_usage_millicores) }}</p><p>Memory Requests：{{ formatMemory(data.memory_requests_bytes) }}　 Memory Usage：{{ formatMemory(data.memory_usage_bytes) }}</p><p v-if="data.requests_estimated">部分请求量为估算值。</p></el-card><el-card><h2>Pod 列表</h2><MonitoringPods :pods="data.pods" /></el-card></template></main></template>
<style scoped>main{max-width:1400px;margin:40px auto;padding:0 20px}.el-card,.el-alert{margin-top:16px}</style>
