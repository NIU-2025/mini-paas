<script setup>
import { ref, onMounted, onUnmounted } from 'vue'
import { status } from '../../api/imageBuilds'
import { buildFailureMessage } from '../../utils/imageBuilds'

const props = defineProps({ taskId: { type: Number, required: true } })
defineEmits(['close'])
const message = ref('正在查询构建状态')
let timer
const controller = new AbortController()
const states = { queued: '排队中', building: '构建中', pushing: '推送中', scanning: '扫描中',
  failed: '失败', cancelled: '已取消', rejected: '已拒绝', scan_blocked: '漏洞扫描阻断', awaiting_approval: '等待处理' }

async function refresh() {
  try {
    const { data } = await status(props.taskId, controller.signal)
    if (data.status === 'succeeded') {
      message.value = (data.auto_enable ? '已登记并启用' : '已登记') + ' · ' + data.target_image_ref
      return
    }
    message.value = buildFailureMessage(data) || states[data.status]
    if (!data.finished_at && !controller.signal.aborted) timer = setTimeout(refresh, 8000)
  } catch { message.value = '暂时无法查询，请到镜像管理查看' }
}
onMounted(refresh)
onUnmounted(() => { controller.abort(); clearTimeout(timer) })
</script>

<template>
  <div class="progress" role="status">
    <router-link to="/admin/images" :title="message">构建 #{{ taskId }} · {{ message }}</router-link>
    <el-button link aria-label="关闭构建进度" @click="$emit('close')">关闭</el-button>
  </div>
</template>

<style scoped>
.progress { display: flex; align-items: center; gap: 8px; margin-bottom: 6px; font-size: 12px; }
a { flex: 1; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
</style>
