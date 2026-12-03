<script setup>
import { onMounted, ref } from 'vue'
import { checkLive, checkReady } from '../api/health'
const backend = ref('检查中')
const database = ref('检查中')
const api = ref('检查中')
onMounted(async () => {
  try { await checkLive(); backend.value = '正常' } catch { backend.value = '不可用' }
  try { await checkReady(); database.value = '已连接'; api.value = '成功' } catch { database.value = '不可用或无法确认'; api.value = '失败' }
})
</script>
<template><main><h1>Mini-PaaS</h1><el-card><p>Frontend Status：正常</p><p>Backend Status：{{ backend }}</p><p>Database Status：{{ database }}</p><p>API Health Check：{{ api }}</p></el-card></main></template>
<style scoped>main { max-width: 640px; margin: 80px auto; padding: 0 20px; font-family: sans-serif; }</style>
