<script setup>
import { computed, onMounted, reactive, ref } from 'vue'
import { useRoute } from 'vue-router'
import { agentTools, agentExecutions, agentToolStatistics, adminOperationAudits, adminOperationAudit } from '../../api/agent'
import { actionLabel, statusLabel, attemptLabel } from '../../utils/platformOperation'
import { formatRunTime, loadToolCatalog } from '../../utils/agent-monitoring'
import PlatformOperation from '../../components/PlatformOperation.vue'

const route = useRoute()
const tab = ref(['operations','audit'].includes(route.query.tab) ? route.query.tab : 'tools')
const tools = ref([]), executions = ref([]), operations = ref([]), statistics = ref(null), catalogStats = ref(null)
const busy = ref(false), detail = ref(null), detailOpen = ref(false), days = ref(7)
const errors = reactive({ catalog: '', audit: '', operations: '', detail: '' })
const error = computed(() => Object.values(errors).filter(Boolean).join(' '))
const base = { page: 1, page_size: 10, user_id: null, status: '', operation_id: '' }
const filters = reactive({ ...base, tool_name: '', authorization_status: '' })
const operationFilters = reactive({ ...base, action: '', namespace: '', resource_type: '', source: '', approval_status: '', resource_name: '', days: null })
const totals = reactive({ executions: 0, operations: 0 })
const search = ref(''), risk = ref('all'), role = ref('all'), scope = ref('all'), visibility = ref('all'), availability = ref('all')
const toolPage = ref(1), pageSize = 10
const scopeLabels = { own: '本人', cluster: '集群只读', platform: '平台镜像', knowledge: '知识库', platform_controller: '平台控制器', platform_pod: '平台 Pod' }
const ranges = [[1,'近 24 小时'],[7,'近 7 天'],[30,'近 30 天'],[90,'近 90 天'],[0,'全部保留记录']]
const period = computed(() => days.value ? { scope: 'period', days: days.value } : { scope: 'all' })
const statByName = computed(() => Object.fromEntries((catalogStats.value?.items || []).map(item => [item.tool_name, item])))
const filtered = computed(() => tools.value.filter(t => (risk.value === 'all' || t.risk_level === risk.value) &&
  (role.value === 'all' || t.allowed_roles.includes(role.value)) && (scope.value === 'all' || t.resource_scope === scope.value) &&
  (visibility.value === 'all' || t.internal === (visibility.value === 'internal')) &&
  (availability.value === 'all' || t.enabled === (availability.value === 'enabled')) &&
  `${t.name} ${t.description}`.toLowerCase().includes(search.value.toLowerCase())))
const visible = computed(() => filtered.value.slice((toolPage.value - 1) * pageSize, toolPage.value * pageSize))
const cards = computed(() => [
  ['全部工具', tools.value.length], ['只读工具', tools.value.filter(t => t.risk_level === 'readonly').length],
  ['写工具', tools.value.filter(t => t.risk_level === 'write').length], ['当前可用', tools.value.filter(t => t.enabled).length],
  ['所选范围调用', catalogStats.value?.totals.calls],
])
const buckets = { calls:'调用', denied:'授权拒绝', succeeded:'成功', failed:'失败/超时', pending:'等待/执行', cancelled:'取消/拒绝/到期', other:'其他' }
let auditRequest = 0, operationRequest = 0, catalogRequest = 0
async function filteredAudit() {
  const request = ++auditRequest
  const params = { ...period.value, ...filters }
  errors.audit = ''
  statistics.value = null
  executions.value = []
  try {
    const [rows, summary] = await Promise.all([agentExecutions(params), agentToolStatistics(params)])
    if (request !== auditRequest) return
    executions.value = rows.items
    totals.executions = rows.total
    statistics.value = summary
  } catch { if (request === auditRequest) errors.audit = '工具审计加载失败。' }
}
async function filteredOperations() {
  const request = ++operationRequest
  errors.operations = ''
  operations.value = []
  try {
    const rows = await adminOperationAudits({ ...operationFilters })
    if (request !== operationRequest) return
    operations.value = rows.items
    totals.operations = rows.total
  } catch { if (request === operationRequest) errors.operations = '业务审计加载失败。' }
}
async function refresh() {
  const request = ++catalogRequest
  busy.value = true
  errors.catalog = errors.detail = ''
  catalogStats.value = null
  const results = await Promise.allSettled([loadToolCatalog(agentTools), agentToolStatistics(period.value), filteredAudit(), filteredOperations()])
  if (request !== catalogRequest) return
  if (results[0].status === 'fulfilled') tools.value = results[0].value
  else errors.catalog = '目录加载失败。'
  if (results[1].status === 'fulfilled') catalogStats.value = results[1].value
  else errors.catalog += '统计暂不可用。'
  busy.value = false
}
function showTool(tool) {
  detail.value = { ...tool, statistics: catalogStats.value ? statByName.value[tool.name] || { calls: 0 } : null }
  detailOpen.value = true
}
async function showOperation(id) {
  errors.detail = ''
  try {
    detail.value = await adminOperationAudit(id)
    detailOpen.value = true
  } catch { errors.detail = '操作详情加载失败。' }
}
function inspectCalls(name = '', operation_id = '') {
  Object.assign(filters, base, { tool_name: name, operation_id, authorization_status: '' })
  detailOpen.value = false
  tab.value = 'audit'
  if (operation_id) { days.value = 0; refresh() }
  else filteredAudit()
}
function inspectOperation(id) {
  tab.value = 'operations'
  Object.assign(operationFilters, base, { operation_id: id, days: null, action: '', namespace: '', source: '', resource_name: '', resource_type: '', approval_status: '' })
  filteredOperations()
  showOperation(id)
}
onMounted(() => {
  const id = route.query.operation_id
  if (id) { operationFilters.operation_id = id; tab.value = 'operations'; showOperation(id) }
  refresh()
})
</script>

<template>
  <main>
    <div class="page-heading">
      <div><h1>工具管理</h1><p>查看当前后端进程的工具状态。统计仅涵盖仍保留的 Agent 调用记录。</p></div>
      <div class="page-actions">
        <el-select v-model="days" style="width:160px" @change="filters.page = 1; refresh()">
          <el-option v-for="[value,label] in ranges" :key="value" :value="value" :label="label"/>
        </el-select>
        <el-button :loading="busy" @click="refresh">刷新</el-button>
      </div>
    </div>
    <el-alert v-if="error" :title="error" type="error" :closable="false"><el-button link @click="refresh">重试</el-button></el-alert>
    <div class="stats"><div v-for="[label,value] in cards" :key="label" class="stat-card">
      <span>{{ label }}</span><strong>{{ busy || errors.catalog ? '—' : value ?? '—' }}</strong>
    </div></div>
    <el-tabs v-model="tab">
      <el-tab-pane label="工具目录" name="tools">
        <section class="table-surface">
          <p class="note">实际调用还需满足账号权限及个人模型配置。内部工具只由审批工作流调度。</p>
          <div class="filters">
            <el-input v-model="search" placeholder="搜索工具名或说明" clearable @input="toolPage=1"/>
            <el-select v-model="risk" @change="toolPage=1"><el-option label="全部类型" value="all"/><el-option label="只读" value="readonly"/><el-option label="写操作" value="write"/></el-select>
            <el-select v-model="role" @change="toolPage=1"><el-option label="全部角色" value="all"/><el-option label="管理员" value="admin"/><el-option label="普通用户" value="user"/></el-select>
            <el-select v-model="scope" @change="toolPage=1"><el-option label="全部范围" value="all"/><el-option v-for="s in [...new Set(tools.map(t => t.resource_scope))]" :key="s" :label="scopeLabels[s] || s" :value="s"/></el-select>
            <el-select v-model="visibility" @change="toolPage=1"><el-option label="全部可见方式" value="all"/><el-option label="内部工具" value="internal"/><el-option label="Agent 可调用" value="public"/></el-select>
            <el-select v-model="availability" @change="toolPage=1"><el-option label="全部状态" value="all"/><el-option label="当前可用" value="enabled"/><el-option label="不可用" value="disabled"/></el-select>
          </div>
          <el-table v-loading="busy" :data="visible" :empty-text="errors.catalog || '暂无匹配工具'">
            <el-table-column label="工具名称与说明" min-width="280"><template #default="{row}"><code>{{ row.name }}</code><div>{{ row.description }}</div></template></el-table-column>
            <el-table-column label="类型与审批" width="125"><template #default="{row}">{{ row.requires_approval ? '写入 · 需确认' : '只读 · 免审批' }}</template></el-table-column>
            <el-table-column label="可见方式" width="120"><template #default="{row}">{{ row.internal ? '内部工具' : 'Agent 可调用' }}</template></el-table-column>
            <el-table-column label="角色 / 范围" min-width="155"><template #default="{row}">{{ row.allowed_roles.map(r => r === 'admin' ? '管理员' : '普通用户').join('、') }}<div>{{ scopeLabels[row.resource_scope] || row.resource_scope }}</div></template></el-table-column>
            <el-table-column label="状态" min-width="135"><template #default="{row}"><el-tag :type="row.enabled ? 'success' : 'warning'">{{ row.enabled ? '当前可用' : '不可用' }}</el-tag><div>{{ row.reason }}</div></template></el-table-column>
            <el-table-column label="调用次数" width="95"><template #default="{row}"><el-button link type="primary" @click="inspectCalls(row.name)">{{ catalogStats ? statByName[row.name]?.calls ?? 0 : '—' }}</el-button></template></el-table-column>
            <el-table-column label="最近调用" min-width="165"><template #default="{row}">{{ !catalogStats ? '—' : statByName[row.name] ? formatRunTime(statByName[row.name].last_called_at) : '所选范围无记录' }}</template></el-table-column>
            <el-table-column width="70" fixed="right"><template #default="{row}"><el-button link type="primary" @click="showTool(row)">详情</el-button></template></el-table-column>
          </el-table>
          <div class="pager"><el-pagination v-model:current-page="toolPage" :page-size="pageSize" :total="filtered.length" layout="total, prev, pager, next"/></div>
        </section>
      </el-tab-pane>
      <el-tab-pane label="工具审计" name="audit">
        <section class="table-surface" v-loading="busy">
          <p class="note">每次调用尝试计一次。计划生成、请求受理和业务完成分别记录，授权拒绝是独立的权限统计。</p>
          <div class="filters">
            <el-input v-model="filters.tool_name" placeholder="工具名称" clearable/>
            <el-input-number v-model="filters.user_id" :min="1" placeholder="用户 ID"/>
            <el-input v-model="filters.operation_id" placeholder="操作编号" clearable/>
            <el-input v-model="filters.status" placeholder="执行状态" clearable/>
            <el-select v-model="filters.authorization_status" clearable placeholder="授权状态"><el-option label="允许" value="allowed"/><el-option label="拒绝" value="denied"/></el-select>
            <el-button @click="filters.page=1; filteredAudit()">筛选</el-button>
          </div>
          <template v-if="statistics">
            <div class="filters"><span v-for="(label,key) in buckets" :key="key">{{ label }} {{ statistics.totals[key] }}</span></div>
            <el-table :data="statistics.items" max-height="320">
              <el-table-column prop="tool_name" label="按工具汇总" min-width="230"/>
              <el-table-column v-for="(label,key) in buckets" :key="key" :prop="key" :label="label" min-width="105"/>
              <el-table-column label="最近调用" min-width="165"><template #default="{row}">{{ formatRunTime(row.last_called_at) }}</template></el-table-column>
            </el-table>
          </template>
          <h3>调用明细</h3>
          <el-table :data="executions" :empty-text="errors.audit || '暂无调用'">
            <el-table-column type="expand"><template #default="{row}"><pre>{{ JSON.stringify(row.arguments, null, 2) }}</pre>{{ row.result_summary || '—' }} {{ row.error_code }}</template></el-table-column>
            <el-table-column label="时间" min-width="165"><template #default="{row}">{{ formatRunTime(row.created_at) }}</template></el-table-column>
            <el-table-column prop="tool_name" label="工具" min-width="210"/>
            <el-table-column label="类型"><template #default="{row}">{{ row.risk_level === 'write' ? '写操作' : '只读' }}</template></el-table-column>
            <el-table-column label="用户" min-width="115"><template #default="{row}">{{ row.username }} #{{ row.user_id }}</template></el-table-column>
            <el-table-column label="授权"><template #default="{row}">{{ statusLabel(row.authorization_status) }}</template></el-table-column>
            <el-table-column label="执行" min-width="140"><template #default="{row}">{{ attemptLabel(row) }}</template></el-table-column>
            <el-table-column label="耗时 ms"><template #default="{row}">{{ row.duration_ms ?? '—' }}</template></el-table-column>
            <el-table-column label="运行编号" min-width="155" show-overflow-tooltip><template #default="{row}"><router-link v-if="row.run_id" :to="{path:'/admin/agent',query:{run_id:row.run_id}}">{{ row.run_id }}</router-link></template></el-table-column>
            <el-table-column label="操作编号" min-width="165"><template #default="{row}"><a v-if="row.operation_id" href="#" @click.prevent="inspectOperation(row.operation_id)">{{ row.operation_id }}</a></template></el-table-column>
            <el-table-column prop="error_code" label="错误码" min-width="130"/>
          </el-table>
          <div class="pager"><el-pagination v-model:current-page="filters.page" :page-size="filters.page_size" :total="totals.executions" layout="total, prev, pager, next" @current-change="filteredAudit"/></div>
        </section>
      </el-tab-pane>
      <el-tab-pane label="业务操作审计" name="operations">
        <section class="table-surface" v-loading="busy">
          <div class="filters">
            <el-select v-model="operationFilters.source" placeholder="来源" clearable><el-option label="网页" value="ui"/><el-option label="Agent" value="agent"/></el-select>
            <el-input-number v-model="operationFilters.user_id" :min="1" placeholder="用户 ID"/>
            <el-input v-for="(label,key) in {action:'动作',status:'执行状态',approval_status:'审批状态',resource_type:'资源类型',namespace:'命名空间',resource_name:'资源名称',operation_id:'操作编号'}" :key="key" v-model="operationFilters[key]" :placeholder="label" clearable/>
            <el-select v-model="operationFilters.days" clearable placeholder="全部保留记录"><el-option v-for="[n,label] in ranges.slice(0,4)" :key="n" :label="label" :value="n"/></el-select>
            <el-button @click="operationFilters.page=1; filteredOperations()">筛选</el-button>
          </div>
          <el-table :data="operations" :empty-text="errors.operations || '暂无操作'">
            <el-table-column label="时间" min-width="165"><template #default="{row}">{{ formatRunTime(row.created_at) }}</template></el-table-column>
            <el-table-column label="操作者" min-width="105"><template #default="{row}">{{ row.actor_name }} #{{ row.actor_user_id }}</template></el-table-column>
            <el-table-column prop="source" label="来源"/>
            <el-table-column label="动作" min-width="140"><template #default="{row}">{{ actionLabel[row.action_type] || row.action_type }}</template></el-table-column>
            <el-table-column prop="resource_type" label="类型" min-width="110"/>
            <el-table-column label="资源" min-width="175"><template #default="{row}">{{ row.namespace }}/{{ row.resource_name }}</template></el-table-column>
            <el-table-column prop="target_user_id" label="目标用户"/>
            <el-table-column label="审批" min-width="110"><template #default="{row}">{{ statusLabel(row.approval_status) }}</template></el-table-column>
            <el-table-column label="执行" min-width="110"><template #default="{row}">{{ statusLabel(row.execution_status) }}</template></el-table-column>
            <el-table-column prop="result_summary" label="结果" show-overflow-tooltip min-width="170"/>
            <el-table-column fixed="right" width="70"><template #default="{row}"><el-button link type="primary" @click="showOperation(row.operation_id)">详情</el-button></template></el-table-column>
          </el-table>
          <div class="pager"><el-pagination v-model:current-page="operationFilters.page" :page-size="operationFilters.page_size" :total="totals.operations" layout="total, prev, pager, next" @current-change="filteredOperations"/></div>
        </section>
      </el-tab-pane>
    </el-tabs>
    <el-drawer v-model="detailOpen" title="详情" size="min(680px, 95vw)">
      <template v-if="detail?.operation_id">
        <PlatformOperation v-if="detail.platform_preview" :operation="detail"/>
        <el-button v-if="detail.calls?.length" type="primary" link @click="inspectCalls('', detail.operation_id)">查看关联工具调用</el-button>
        <el-button link @click="showOperation(detail.operation_id)">刷新详情</el-button>
      </template>
      <pre>{{ JSON.stringify(detail, null, 2) }}</pre>
    </el-drawer>
  </main>
</template>
<style scoped>
.stats{display:grid;grid-template-columns:repeat(auto-fit,minmax(140px,1fr));gap:var(--panel-gap);margin:16px 0}
.note,h3{padding:14px 20px 0;margin:0;color:var(--text-secondary);font-size:13px}
.filters{display:flex;flex-wrap:wrap;gap:10px;padding:14px 20px;align-items:center}
.filters .el-input,.filters .el-select,.filters .el-input-number{width:160px}
.pager{padding:16px 20px;overflow:auto}
a{color:var(--el-color-primary);overflow-wrap:anywhere}
pre,code{white-space:pre-wrap;overflow-wrap:anywhere}
</style>
