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
  background: #f1f3f6;
  color: #475467;
  font-size: 12px;
  overflow-wrap: anywhere;
}
.status-dot {
  width: 7px;
  height: 7px;
  flex: none;
  border-radius: 50%;
  background: #667085;
}
.success {
  background: #eaf7ee;
  color: #176b38;
}
.success .status-dot {
  background: #228a4b;
}
.danger {
  background: #fff0f0;
  color: #a32525;
}
.danger .status-dot {
  background: #c03939;
}
.warning {
  background: #fff5e6;
  color: #8b5200;
}
.warning .status-dot {
  background: #b96b00;
}
.processing {
  background: #ebf2ff;
  color: #1e51a3;
}
.processing .status-dot {
  background: #3267bd;
}
</style>
