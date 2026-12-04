<script setup>
defineProps({ quota: { type: Object, required: true } })
</script>
<template>
  <div>
    <el-alert v-if="quota.over_quota" title="已预留资源超过当前配额，请联系管理员" type="error" :closable="false" />
    <p>同步状态：{{ quota.k8s_sync_status === 'synced' && quota.quota_version === quota.k8s_synced_version ? '已同步' : quota.k8s_sync_status === 'error' ? '同步异常，请联系管理员' : '正在同步' }}</p>
    <el-table :data="[
      { name: 'CPU (m)', total: quota.cpu.quota_millicores, used: quota.cpu.allocated_millicores, available: quota.cpu.available_millicores },
      { name: '内存 (Mi)', total: quota.memory.quota_mib, used: quota.memory.allocated_mib, available: quota.memory.available_mib },
      { name: '存储 (Gi)', total: quota.storage.quota_gib, used: quota.storage.allocated_gib, available: quota.storage.available_gib }
    ]">
      <el-table-column prop="name" label="资源" /><el-table-column prop="total" label="总配额" /><el-table-column prop="used" label="已预留" /><el-table-column prop="available" label="剩余" />
    </el-table>
  </div>
</template>
