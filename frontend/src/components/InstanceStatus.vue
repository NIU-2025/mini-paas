<script setup>
import { computed } from 'vue'
import { instancePresentation } from '../utils/lifecycle'

const props = defineProps({ row: { type: Object, required: true } })
const status = computed(() => instancePresentation(props.row))
</script>

<template>
  <span class="instance-status" :class="status.tone">
    <span class="status-dot" aria-hidden="true"></span>
    {{ status.text }}
  </span>
</template>

<style scoped>
.instance-status {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  max-width: 100%;
  padding: 5px 8px;
  border-radius: 6px;
  background: var(--surface-muted);
  color: var(--el-text-color-regular);
  font-size: 12px;
  overflow-wrap: anywhere;
}
.status-dot {
  width: 7px;
  height: 7px;
  flex: none;
  border-radius: 50%;
  background: var(--info);
}
.success {
  background: var(--success-soft);
  color: #176b38;
}
.success .status-dot {
  background: var(--success);
}
.danger {
  background: var(--danger-soft);
  color: #a32525;
}
.danger .status-dot {
  background: var(--danger);
}
.warning {
  background: var(--warning-soft);
  color: #8b5200;
}
.warning .status-dot {
  background: var(--warning);
}
.processing {
  background: var(--primary-soft);
  color: var(--primary);
}
.processing .status-dot {
  background: var(--primary);
}
</style>
