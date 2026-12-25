<script setup>
import { computed } from 'vue'
import { statusLabel } from '../utils/platformOperation'
import { formatRunTime } from '../utils/agent-monitoring'
import { evidenceEntries, executionTone, requestTone, safeJson } from '../utils/toolManagement'
const props = defineProps({
  operation: { type: Object, required: true },
  showStatus: { type: Boolean, default: true },
  showTarget: { type: Boolean, default: true },
})
const preview = computed(() => props.operation.platform_preview)
const status = computed(() => props.operation.platform_status)
const changes = computed(() => Array.isArray(preview.value?.changes) ? preview.value.changes : [])
const risks = computed(() => Array.isArray(preview.value?.risks) ? preview.value.risks : [])
const evidence = computed(() => evidenceEntries(status.value?.evidence))
const text = value => value === null || value === undefined || value === '' ? '未设置' : String(value)
const beforeText = change => change.before_present === false ? '未设置' : text(change.before)
const afterText = change => text(change.after)
</script>

<template>
  <section v-if="preview" class="platform-op">
    <template v-if="showTarget">
      <div class="po-target">
        <span class="po-kind">{{ preview.kind || '资源' }}</span>
        <code>{{ preview.namespace }} / {{ preview.name }}</code>
      </div>
      <dl v-if="preview.container_name || preview.controller || preview.reason || preview.time_zone" class="po-facts">
        <div v-if="preview.container_name"><dt>{{ preview.container_type === 'init' ? '初始化容器' : '容器' }}</dt><dd>{{ preview.container_name }}</dd></div>
        <div v-if="preview.controller"><dt>归属控制器</dt><dd>{{ preview.controller.kind }}/{{ preview.controller.name }}</dd></div>
        <div v-if="preview.reason" class="wide"><dt>异常原因</dt><dd>{{ preview.reason }}</dd></div>
        <div v-if="preview.time_zone"><dt>调度时区</dt><dd>{{ preview.time_zone }}</dd></div>
      </dl>
    </template>

    <div v-if="changes.length" class="po-changes">
      <div class="po-block-title">变更内容</div>
      <div v-for="change in changes" :key="change.path" class="po-change">
        <div class="po-field">
          <code>{{ change.label || change.path }}</code>
          <small v-if="change.path && change.path !== change.label">{{ change.path }}</small>
        </div>
        <div class="po-values">
          <span class="po-before">{{ beforeText(change) }}</span>
          <span class="po-arrow" aria-hidden="true">→</span>
          <strong class="po-after">{{ afterText(change) }}</strong>
        </div>
      </div>
    </div>
    <p v-else class="po-empty">未记录字段级变更内容。</p>

    <div v-if="risks.length" class="po-risks">
      <div class="po-block-title">风险提示</div>
      <ul>
        <li v-for="risk in risks" :key="risk">{{ risk }}</li>
      </ul>
    </div>

    <template v-if="showStatus">
      <div v-if="status" class="po-status">
        <div><em>请求状态</em><el-tag :type="requestTone(status.request)" effect="light" round size="small">{{ statusLabel(status.request) }}</el-tag></div>
        <div><em>实际状态</em><el-tag :type="executionTone(status.actual)" effect="light" round size="small">{{ statusLabel(status.actual) }}</el-tag></div>
        <div v-if="status.checked_at"><em>最近核验</em><span>{{ formatRunTime(status.checked_at) }}</span></div>
      </div>
      <div v-if="evidence.rows.length" class="po-evidence">
        <div class="po-block-title">核验信息</div>
        <dl class="po-facts">
          <div v-for="row in evidence.rows" :key="row.key" :class="{ wide: row.key === 'fields' }">
            <dt>{{ row.label }}</dt><dd>{{ row.value }}</dd>
          </div>
        </dl>
      </div>
      <details v-if="evidence.unknown" class="po-tech">
        <summary>核验技术信息</summary>
        <pre>{{ safeJson(evidence.unknown) }}</pre>
      </details>
    </template>

    <details v-if="preview.preflight || preview.uid || preview.resource_version" class="po-tech">
      <summary>技术信息</summary>
      <dl class="po-facts">
        <div v-if="preview.preflight"><dt>预检查</dt><dd>{{ preview.preflight }}</dd></div>
        <div v-if="preview.uid" class="wide"><dt>UID</dt><dd class="mono">{{ preview.uid }}</dd></div>
        <div v-if="preview.resource_version"><dt>resourceVersion</dt><dd class="mono">{{ preview.resource_version }}</dd></div>
      </dl>
    </details>
  </section>
</template>

<style scoped>
.platform-op { display: flex; flex-direction: column; gap: 14px; overflow-wrap: anywhere; }
.po-target { display: flex; align-items: center; flex-wrap: wrap; gap: 8px; }
.po-kind {
  display: inline-flex; align-items: center; padding: 3px 10px; border-radius: 999px;
  font-family: var(--font-mono); font-size: 11px; font-weight: 700; letter-spacing: .06em;
  color: var(--primary); background: var(--primary-soft);
}
.po-target code { font-family: var(--font-mono); font-size: 12.5px; font-weight: 600; color: var(--text-primary); }

.po-facts { display: grid; grid-template-columns: repeat(auto-fit, minmax(160px, 1fr)); gap: 10px 18px; margin: 0; }
.po-facts > div { min-width: 0; }
.po-facts > div.wide { grid-column: 1 / -1; }
.po-facts dt { margin-bottom: 3px; font-family: var(--font-mono); font-size: 10.5px; letter-spacing: .08em; text-transform: uppercase; color: var(--text-secondary); }
.po-facts dd { margin: 0; font-size: 13px; font-weight: 600; color: var(--text-primary); overflow-wrap: anywhere; }
.po-facts dd.mono { font-family: var(--font-mono); font-size: 11.5px; font-weight: 500; line-height: 1.6; }

.po-block-title { margin-bottom: 8px; font-size: 12px; font-weight: 700; letter-spacing: .02em; color: var(--text-secondary); }
.po-changes { display: flex; flex-direction: column; }
.po-change {
  display: flex; flex-direction: column; gap: 8px; padding: 12px 14px; margin-bottom: 8px;
  border: 1px solid var(--border); border-radius: 12px; background: var(--surface-muted);
}
.po-field { display: flex; align-items: baseline; flex-wrap: wrap; gap: 8px; min-width: 0; }
.po-field code {
  padding: 2px 8px; border-radius: 6px; background: var(--surface);
  border: 1px solid var(--border); font-family: var(--font-mono); font-size: 12px; font-weight: 600; color: var(--text-primary);
}
.po-field small { font-family: var(--font-mono); font-size: 10.5px; color: var(--text-secondary); overflow-wrap: anywhere; }
.po-values { display: flex; align-items: baseline; flex-wrap: wrap; gap: 8px; }
.po-before {
  padding: 3px 9px; border-radius: 8px; background: var(--danger-soft); color: #a33440;
  font-family: var(--font-mono); font-size: 12px; text-decoration: line-through; text-decoration-color: rgb(224 79 95 / 45%);
  overflow-wrap: anywhere;
}
.po-arrow { color: var(--text-secondary); font-size: 13px; }
.po-after {
  padding: 3px 9px; border-radius: 8px; background: var(--success-soft); color: #0b6b50;
  font-family: var(--font-mono); font-size: 12px; font-weight: 700; overflow-wrap: anywhere;
}
.po-empty { margin: 0; color: var(--text-secondary); font-size: 13px; }

.po-risks { padding: 12px 14px; border: 1px solid #f3d9a8; border-radius: 12px; background: var(--warning-soft); }
.po-risks .po-block-title { color: #9a6110; }
.po-risks ul { margin: 0; padding-left: 18px; display: flex; flex-direction: column; gap: 4px; }
.po-risks li { font-size: 12.5px; line-height: 1.6; color: #7c4e0b; }

.po-status {
  display: flex; flex-wrap: wrap; gap: 10px 20px; padding: 12px 14px;
  border: 1px solid var(--border); border-radius: 12px; background: var(--surface);
}
.po-status > div { display: flex; align-items: center; gap: 8px; }
.po-status em { font-style: normal; font-size: 12px; color: var(--text-secondary); }
.po-status span { font-size: 12.5px; color: var(--text-primary); font-variant-numeric: tabular-nums; }

.po-evidence { padding: 12px 14px; border: 1px solid var(--border); border-radius: 12px; background: var(--surface); }

.po-tech summary { cursor: pointer; font-size: 12px; color: var(--text-secondary); }
.po-tech pre {
  margin: 10px 0 0; padding: 12px; max-height: 220px; overflow: auto; white-space: pre-wrap; overflow-wrap: anywhere;
  border-radius: 10px; background: #101828; color: #dbe6f5; font-family: var(--font-mono); font-size: 11px; line-height: 1.6;
}
.po-tech .po-facts { margin-top: 10px; }
</style>
