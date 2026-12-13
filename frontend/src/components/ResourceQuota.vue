<script setup>
import { computed } from 'vue'
import { formatQuotaCpu, formatQuotaMemory, formatQuotaStorage } from '../utils/quota'
const props = defineProps({ quota: { type: Object, required: true } })
const resources = computed(() => [
  { name: 'CPU', format: formatQuotaCpu, total: props.quota.cpu.quota_millicores, used: props.quota.cpu.allocated_millicores, available: props.quota.cpu.available_millicores },
  { name: '内存', format: formatQuotaMemory, total: props.quota.memory.quota_mib, used: props.quota.memory.allocated_mib, available: props.quota.memory.available_mib },
  { name: '工作空间存储', format: formatQuotaStorage, total: props.quota.storage.quota_gib, used: props.quota.storage.allocated_gib, available: props.quota.storage.available_gib },
])
const syncText = computed(() => props.quota.k8s_sync_status === 'synced' && props.quota.quota_version === props.quota.k8s_synced_version ? '已同步' : props.quota.k8s_sync_status === 'error' ? '同步异常，请联系管理员' : '正在同步')
</script>
<template>
  <div class="quota-list">
    <el-alert v-if="quota.over_quota" title="已预留资源超过当前配额，请联系管理员" type="error" :closable="false" />
    <div class="quota-sync">
      <span class="sync-dot" :class="{ warning: syncText !== '已同步' }">
      </span>配额{{ syncText }}</div>
      <div v-for="item in resources" :key="item.name" class="quota-item">
        <div class="quota-line">
          <strong>{{ item.name }}</strong>
          <span>
            <b>{{ item.format(item.used) }}</b> <em>/ {{ item.format(item.total) }}</em>
            </span>
          </div>
          <div class="quota-track" role="progressbar" :aria-label="item.name + '已预留'" :aria-valuetext="`已预留 ${item.format(item.used)}，总配额 ${item.format(item.total)}`" :aria-valuenow="item.used" :aria-valuemin="0" :aria-valuemax="Math.max(item.total, item.used)">
            <span :style="{ width: item.total ? Math.min(item.used / item.total * 100, 100) + '%' : '0%' }">
            </span>
          </div>
          <div class="quota-meta">
            <span>已预留</span>
            <span>剩余 {{ item.format(item.available) }}</span>
          </div>
        </div>
      </div>
    </template>
<style scoped>
.quota-sync {
  display: flex;
  align-items: center;
  gap: 7px;
  font-size: 12px;
  color: var(--text-secondary);
  margin: 14px 0 19px;
}
.sync-dot {
  width: 7px;
  height: 7px;
  border-radius: 50%;
  background: var(--success);
}
.sync-dot.warning {
  background: var(--warning);
}
.quota-item+.quota-item {
  margin-top: 21px;
}
.quota-line,.quota-meta {
  display: flex;
  justify-content: space-between;
  gap: 10px;
}
.quota-line {
  font-size: 13px;
}
.quota-line strong {
  font-weight: 600;
}
.quota-line b {
  font-weight: 600;
}
.quota-line em {
  font-style: normal;
  color: var(--text-secondary);
}
.quota-track {
  height: 6px;
  border-radius: 8px;
  background: var(--track);
  overflow: hidden;
  margin: 10px 0 7px;
}
.quota-track span {
  display: block;
  height: 100%;
  background: var(--primary);
  border-radius: 8px;
}
.quota-meta {
  font-size: 12px;
  color: var(--text-secondary);
}
</style>
