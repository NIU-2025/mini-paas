<script setup>
import { ref } from 'vue'
import MonitoringTrends from '../../components/MonitoringTrends.vue'
const trends = ref(null)
import { getWorkspaceMonitoring } from '../../api/monitoring'
import { useMonitoring } from '../../composables/useMonitoring'
import { formatCpu, formatMemory, collectedAt, sourceStatus } from '../../utils/monitoring'
import MonitoringPods from '../../components/MonitoringPods.vue'
const { data, loading, error, lastSuccess, refresh } = useMonitoring(getWorkspaceMonitoring)
</script>
<template>
  <main>
    <div class="page-heading">
      <div>
        <h1>资源监控</h1>
        <p>查看工作空间内的资源请求和实际使用情况。</p>
      </div>
      <div class="page-actions">
        <el-button :loading="loading" @click="refresh(); trends?.refresh()">刷新数据</el-button>
      </div>
    </div>
    <div class="update-note">
      <span class="update-dot">
      </span>每 30 秒刷新 · 最后成功采集：{{ collectedAt(lastSuccess) }}
      <template v-if="data"> · Kubernetes {{ sourceStatus(data.sources?.kubernetes?.status) }} · Metrics Server {{ sourceStatus(data.sources?.metrics_server?.status) }}</template></div>
      <el-alert v-if="error" title="当前状态刷新失败，已有数据可能过期" type="error" :closable="false" class="notice" />
      <el-skeleton v-if="loading && !data" :rows="6" animated />
      <template v-if="data">
        <el-alert v-if="!data.namespace_exists" title="工作空间尚不存在，请联系管理员" type="warning" :closable="false" class="notice" />
        <el-alert v-else-if="!data.metrics_available || !data.metrics_complete" title="部分实际使用量暂无指标" type="warning" :closable="false" class="notice" />
        <div class="monitor-stats">
          <div v-for="item in [{label:'Pod 总数',value:data.pod_count},{label:'运行中',value:data.running_pod_count},{label:'等待中',value:data.pending_pod_count},{label:'异常 Pod',value:data.abnormal_pod_count},{label:'容器重启',value:data.restart_count}]" :key="item.label" class="stat-card">
            <span>{{ item.label }}</span>
            <strong>{{ item.value }}</strong>
            <small>工作空间 Pod</small>
          </div>
        </div>
      </template>
      <template v-if="data">
        <div class="monitor-grid">
          <section class="monitor-panel">
            <div class="panel-heading">
              <div>
                <h2>资源使用情况</h2>
                <p>Pod 申请量来自 Kubernetes，实际使用量来自 Metrics Server。</p>
              </div>
            </div>
            <div class="metrics-row">
              <div class="metric-label">
                <strong>CPU</strong>
                <small>计算资源</small>
              </div>
              <div>
                <span>已申请</span>
                <b>{{ formatCpu(data.cpu_requests_millicores) }}</b>
              </div>
              <div>
                <span>实际使用</span>
                <b>{{ formatCpu(data.cpu_usage_millicores) }}</b>
              </div>
            </div>
            <div class="metrics-row">
              <div class="metric-label">
                <strong>内存</strong>
                <small>Memory</small>
              </div>
              <div>
                <span>已申请</span>
                <b>{{ formatMemory(data.memory_requests_bytes) }}</b>
              </div>
              <div>
                <span>实际使用</span>
                <b>{{ formatMemory(data.memory_usage_bytes) }}</b>
              </div>
            </div>
            <p v-if="data.requests_estimated" class="estimate">部分请求量为估算值。</p>
          </section>
          <section class="monitor-panel">
            <div class="panel-heading">
              <div>
                <h2>工作空间信息</h2>
              </div>
            </div>
            <dl>
              <div>
                <dt>用户</dt>
                <dd>{{ data.username }}</dd>
              </div>
              <div>
                <dt>Namespace</dt>
                <dd>{{ data.namespace_name }}</dd>
              </div>
              <div>
                <dt>初始化状态</dt>
                <dd>{{ data.namespace_status }}</dd>
              </div>
              <div>
                <dt>PVC 实际用量</dt>
                <dd>{{ data.pvc_usage?.reason || '暂无数据' }}</dd>
              </div>
            </dl>
            <router-link class="panel-link" to="/">查看我的资源配额 →</router-link>
          </section>
        </div>
      </template>
      <MonitoringTrends ref="trends" scope="workspace" />
      <template v-if="data">
        <section class="table-surface pods-panel">
          <div class="table-heading">
            <div>
              <h2>Pod 列表</h2>
              <p>异常优先，点击 Pod 查看容器状态、趋势、事件与日志</p>
            </div>
          </div>
          <MonitoringPods :pods="data.pods" />
        </section>
      </template>
    </main>
  </template>
<style scoped>
.update-note {
  font-size: 12px;
  color: var(--text-secondary);
  margin: -8px 0 20px;
}
.update-dot {
  display: inline-block;
  width: 6px;
  height: 6px;
  background: var(--success);
  border-radius: 50%;
  margin-right: 7px;
}
.monitor-stats {
  display: grid;
  grid-template-columns: repeat(5,minmax(0,1fr));
  gap: var(--panel-gap);
}

.monitor-grid {
  display: grid;
  grid-template-columns: minmax(0, 1.4fr) minmax(0, 1fr);
  gap: var(--panel-gap);
  margin-top: var(--panel-gap);
}
.panel-heading h2 {
  font-size: 16px;
  margin: 8px 0 0;
}
.panel-heading p {
  font-size: 12px;
  color: var(--text-secondary);
  margin: 8px 0 0;
}
.metrics-row {
  display: grid;
  grid-template-columns: 1.2fr 1fr 1fr;
  gap: 10px;
  align-items: center;
  padding: 20px 0;
  border-bottom: 1px solid var(--border);
}
.metrics-row:last-of-type {
  border-bottom: 0;
  padding-bottom: 0;
}
.metrics-row span,.metrics-row small {
  display: block;
  color: var(--text-secondary);
  font-size: 11px;
}
.metrics-row b,.metrics-row strong {
  display: block;
  font-size: 13px;
  margin-top: 7px;
}
.metric-label small {
  margin-top: 7px;
}
.estimate {
  color: var(--warning);
  font-size: 12px;
}
dl {
  margin: 20px 0;
}
dl div {
  display: flex;
  justify-content: space-between;
  gap: 10px;
  padding: 8px 0;
  font-size: 12px;
}
dt {
  color: var(--text-secondary);
}
dd {
  margin: 0;
  overflow-wrap: anywhere;
  text-align: right;
}
.panel-link {
  display: block;
  border-top: 1px solid var(--border);
  padding-top: 15px;
  text-decoration: none;
  font-size: 12px;
  font-weight: 600;
}
.pods-panel {
  margin-top: var(--panel-gap);
}
@media(max-width:1000px) {
  .monitor-stats {
    grid-template-columns: repeat(2,1fr);
  }
}
@media(max-width:767px) {
  .monitor-grid {
    grid-template-columns: 1fr;
  }

  .stat-card strong {
    font-size: 23px;
  }
  .metrics-row {
    grid-template-columns: 1fr 1fr 1fr;
  }
  .monitor-panel { overflow-wrap: anywhere; }
}
</style>
