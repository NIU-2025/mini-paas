<script setup>
import { computed, onMounted, ref } from 'vue'
import { getInstances } from '../api/instances'
import { getMyResourceQuota } from '../api/resourceQuotas'
import InstanceStatus from '../components/InstanceStatus.vue'
import ResourceQuota from '../components/ResourceQuota.vue'
import { useUserStore } from '../stores/user'
import { instancePresentation } from '../utils/lifecycle'

const user = useUserStore()
const quota = ref(null), quotaError = ref(false), quotaLoading = ref(false)
const instances = ref(null), instanceError = ref(false), instanceLoading = ref(false)

async function loadQuota() {
  if (quotaLoading.value) return
  quotaLoading.value = true
  try {
    quota.value = (await getMyResourceQuota()).data
    quotaError.value = false
  } catch {
    quotaError.value = true
  } finally {
    quotaLoading.value = false
  }
}

async function loadInstances() {
  if (instanceLoading.value) return
  instanceLoading.value = true
  try {
    instances.value = (await getInstances()).data
    instanceError.value = false
  } catch {
    instanceError.value = true
  } finally {
    instanceLoading.value = false
  }
}

const statistics = computed(() => {
  if (!instances.value || instanceError.value) return null
  const counts = { total: instances.value.length, running: 0, stopped: 0, error: 0 }
  for (const row of instances.value) {
    const category = instancePresentation(row).category
    if (category) counts[category]++
  }
  return counts
})
const recent = computed(() => [...(instances.value || [])]
  .sort((a, b) => (Date.parse(b.created_at) || 0) - (Date.parse(a.created_at) || 0)).slice(0, 5))

onMounted(() => { loadQuota(); loadInstances() })
function refreshAll() { loadQuota(); loadInstances() }
</script>

<template>
  <main class="overview">
    <div class="page-heading">
      <div><p class="overview-eyebrow">WORKSPACE / OVERVIEW</p><h1>工作空间总览</h1><p>查看实例状态、资源配额和工作空间信息。</p></div>
      <div class="page-actions"><el-button :loading="instanceLoading || quotaLoading" @click="refreshAll">刷新概览</el-button><el-button type="primary" @click="$router.push({ path: '/instances', query: { create: '1' } })">创建实例</el-button></div>
    </div>
    <el-alert v-if="user.namespaceStatus !== 'ready'" :title="user.namespaceStatus === 'failed' ? '工作空间初始化失败，请联系管理员' : '工作空间正在初始化'" type="warning" :closable="false" class="notice" />
    <el-alert v-if="instanceError" title="实例数据加载失败，请重试" type="error" :closable="false" class="notice">
      <el-button text @click="loadInstances">重试</el-button>
    </el-alert>
    <div class="summary-grid">
      <router-link v-for="item in [{ label: '实例总数', key: 'total' }, { label: '运行中', key: 'running' }, { label: '已停止', key: 'stopped' }, { label: '异常实例', key: 'error' }]" :key="item.key" :to="{ path: '/instances', query: item.key === 'total' ? {} : { status: item.key } }" class="stat-card overview-stat" :class="'stat-' + item.key">
        <span>{{ item.label }}</span>
        <el-skeleton v-if="instanceLoading && !instances" :rows="0" animated />
        <strong v-else>{{ statistics ? statistics[item.key] : '不可用' }}</strong>
        <small>{{ item.key === 'total' ? '当前工作空间' : item.key === 'running' ? '正常运行' : item.key === 'stopped' ? '保留工作空间' : '失败或异常' }}</small>
      </router-link>
    </div>
    <div class="overview-grid overview-primary">
    <section class="surface-panel panel quota-panel">
      <div class="panel-heading">
        <div><h2>我的资源配额</h2><p>已预留资源与剩余配额；预留量不等于实际使用量。</p></div>
        <el-button text :loading="quotaLoading" @click="loadQuota">刷新</el-button>
      </div>
      <ResourceQuota v-if="quota" :quota="quota" />
      <el-alert v-if="quotaError" title="配额加载失败，请重试" type="error" :closable="false">
        <el-button text @click="loadQuota">重试</el-button>
      </el-alert>
      <el-skeleton v-if="quotaLoading && !quota" :rows="4" animated />
    </section>
      <section class="surface-panel panel workspace-panel">
        <div class="panel-heading"><div><h2>工作空间信息</h2><p>当前账号与工作空间状态</p></div></div>
        <dl>
          <div><dt>用户名</dt><dd>{{ user.user?.username || '暂无' }}</dd></div>
          <div><dt>邮箱</dt><dd>{{ user.user?.email || '暂无' }}</dd></div>
          <div><dt>角色</dt><dd>{{ user.roles.join('、') || '暂无' }}</dd></div>
          <div><dt>Namespace</dt><dd>{{ user.namespaceName || '暂无' }}</dd></div>
          <div><dt>初始化状态</dt><dd>{{ user.namespaceStatus || '暂无' }}</dd></div>
        </dl>
        <router-link class="panel-link" to="/workspace/monitoring">查看资源监控 →</router-link>
      </section>
    </div>
      <section class="surface-panel panel recent-panel">
        <div class="panel-heading">
          <div><h2>最近实例</h2><p>按创建时间展示最近的实例</p></div>
          <router-link to="/instances">查看全部</router-link>
        </div>
        <el-skeleton v-if="instanceLoading && !instances" :rows="4" animated />
        <p v-else-if="instanceError" class="muted">实例数据暂不可用，请刷新重试。</p>
        <p v-else-if="!recent.length" class="muted">暂无实例，<router-link :to="{ path: '/instances', query: { create: '1' } }">创建第一个实例</router-link>。</p>
        <div v-for="row in !instanceError ? recent : []" :key="row.id" class="recent-row">
          <div><strong>{{ row.name }}</strong><small>{{ row.image_name || row.image_ref || '暂无镜像' }}</small></div>
          <span class="recent-spec">{{ row.cpu_millicores }}m · {{ row.memory_mib }}Mi · {{ row.storage_gib }}Gi</span>
          <InstanceStatus :row="row" />
          <router-link to="/instances">查看</router-link>
        </div>
      </section>
  </main>
</template>

<style scoped>
.summary-grid {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: var(--panel-gap);
}
.overview-eyebrow {
  margin: 0 0 10px !important;
  color: var(--primary) !important;
  font-family: var(--font-mono);
  font-size: 10.5px !important;
  font-weight: 600;
  letter-spacing: .14em;
  display: inline-flex;
  align-items: center;
  gap: 8px;
}
.overview-eyebrow::before {
  content: '';
  width: 18px;
  height: 2px;
  border-radius: 2px;
  background: linear-gradient(90deg, var(--primary), var(--accent));
}
.overview-stat { overflow: hidden; text-decoration:none; color:inherit; transition:transform .2s ease, box-shadow .2s ease, border-color .2s ease; }
.overview-stat:hover { transform:translateY(-3px); box-shadow: var(--panel-shadow-hover); border-color: #d9d4fb; }
.overview-stat::before { content: ''; position: absolute; left: 0; top: 22px; bottom: 22px; width: 3px; border-radius: 0 3px 3px 0; background: var(--primary); }
.stat-running::before { background: var(--success); }
.stat-stopped::before { background: var(--info); }
.stat-error::before { background: var(--danger); }
.panel {
  padding: var(--panel-padding);
}
.stat-card strong {
  margin-bottom: 0;
  font-variant-numeric: tabular-nums;
}
.quota-panel { margin-top: 0; }
.recent-panel { margin-top: var(--panel-gap); }
.recent-spec { color:var(--text-secondary); font-size:12px; }
.panel-heading {
  display: flex;
  justify-content: space-between;
  align-items: flex-start;
  gap: 12px;
}
.panel-heading h2 {
  margin: 0;
  font-family: var(--font-display);
  font-size: 17px;
  font-weight: 700;
  letter-spacing: -.025em;
}
.panel-heading p {
  margin: 8px 0 0;
  font-size: 12px;
  color: var(--text-secondary);
}
.panel-heading a, .panel-link {
  font-size: 12px;
  font-weight: 600;
  text-decoration: none;
}
.overview-grid {
  display: grid;
  grid-template-columns: minmax(0, 1.2fr) minmax(0, 1fr);
  gap: var(--panel-gap);
  margin-top: var(--panel-gap);
}
.recent-row, dl div {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 12px;
  padding: 14px 0;
  border-bottom: 1px solid var(--border);
}
.recent-row { margin: 0 -10px; padding-inline: 10px; border-radius: 10px; transition: background-color .16s ease; }
.recent-row:hover { background: var(--surface-muted); }
.recent-row > div {
  min-width: 0;
  flex: 1;
  overflow-wrap: anywhere;
}
.recent-row strong, .recent-row small {
  display: block;
}
.recent-row small {
  margin-top: 5px;
  color: var(--text-secondary);
}
dl {
  margin: 12px 0;
}
dt {
  color: var(--text-secondary);
}
dd {
  margin: 0;
  text-align: right;
  overflow-wrap: anywhere;
}
.panel-link {
  display: block;
  padding-top: 6px;
}
@media (max-width: 1000px) {
  .summary-grid {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
}
@media (max-width: 767px) {
  .recent-row { flex-wrap:wrap; }
  .recent-spec { display:none; }
  .overview-grid {
    grid-template-columns: 1fr;
  }
  .summary-grid { grid-template-columns: 1fr; }
}
</style>
