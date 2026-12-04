<script setup>
import { onMounted, reactive, ref } from 'vue'
import { ElMessage } from 'element-plus'
import { createImage, getAdminImages, updateImage } from '../../api/images'

const rows = ref([]), loading = ref(false), failed = ref(false), dialog = ref(false), busy = ref(false), editId = ref(null)
const form = reactive({ display_name: '', image_ref: '', description: '', image_pull_policy: 'IfNotPresent', startup_command: '', startup_args: '', is_active: true })
async function load() { loading.value = true; try { rows.value = (await getAdminImages()).data; failed.value = false } catch { failed.value = true } finally { loading.value = false } }
function open(row = null) {
  editId.value = row?.id ?? null
  Object.assign(form, { display_name: row?.display_name ?? '', image_ref: row?.image_ref ?? '', description: row?.description ?? '',
    image_pull_policy: row?.image_pull_policy ?? 'IfNotPresent', startup_command: row?.startup_command ? JSON.stringify(row.startup_command) : '',
    startup_args: row?.startup_args ? JSON.stringify(row.startup_args) : '', is_active: row?.is_active ?? true })
  dialog.value = true
}
function parseArray(value) {
  if (!value.trim()) return null
  const parsed = JSON.parse(value)
  if (!Array.isArray(parsed) || parsed.some(item => typeof item !== 'string')) throw new Error('invalid array')
  return parsed
}
async function save() {
  if (!form.display_name.trim() || !form.image_ref.trim() || /\s/.test(form.image_ref)) return ElMessage.warning('请填写有效的镜像名称和地址')
  let command, args
  try { command = parseArray(form.startup_command); args = parseArray(form.startup_args) } catch { return ElMessage.warning('启动命令和参数必须是 JSON 字符串数组') }
  const payload = { display_name: form.display_name, image_ref: form.image_ref, description: form.description || null,
    image_pull_policy: form.image_pull_policy, startup_command: command, startup_args: args, is_active: form.is_active }
  busy.value = true
  try { if (editId.value === null) await createImage(payload); else await updateImage(editId.value, payload); dialog.value = false; ElMessage.success('已保存'); await load() }
  catch (error) { ElMessage.error(error.response?.status === 409 ? '镜像地址已存在' : '保存失败，请检查输入或重试') } finally { busy.value = false }
}
async function toggle(row) { try { await updateImage(row.id, { is_active: !row.is_active }); await load() } catch { ElMessage.error('更新失败') } }
onMounted(load)
</script>
<template><main><p><router-link to="/">返回首页</router-link></p><h1>镜像管理</h1><el-button type="primary" @click="open()">新增镜像</el-button><el-button :loading="loading" @click="load">刷新</el-button><el-alert v-if="failed" title="加载失败，请点击刷新重试" type="error" :closable="false" />
  <el-table v-loading="loading" :data="rows"><el-table-column prop="display_name" label="名称" min-width="130" /><el-table-column prop="image_ref" label="镜像地址" min-width="200" /><el-table-column prop="description" label="说明" min-width="180" /><el-table-column prop="image_pull_policy" label="拉取策略" min-width="130" /><el-table-column label="状态" width="90"><template #default="{row}">{{ row.is_active ? '启用' : '停用' }}</template></el-table-column><el-table-column label="操作" width="150"><template #default="{row}"><el-button link @click="open(row)">编辑</el-button><el-button link @click="toggle(row)">{{ row.is_active ? '停用' : '启用' }}</el-button></template></el-table-column></el-table>
  <el-dialog v-model="dialog" :title="editId === null ? '新增镜像' : '编辑镜像'" width="min(600px, 95vw)"><el-form label-position="top"><el-form-item label="显示名称"><el-input v-model="form.display_name" maxlength="100" /></el-form-item><el-form-item label="镜像地址"><el-input v-model="form.image_ref" maxlength="512" /></el-form-item><el-form-item label="描述"><el-input v-model="form.description" maxlength="500" /></el-form-item><el-form-item label="拉取策略"><el-select v-model="form.image_pull_policy"><el-option v-for="p in ['Always', 'IfNotPresent', 'Never']" :key="p" :label="p" :value="p" /></el-select></el-form-item><el-form-item label="启动命令（可选 JSON 字符串数组）"><el-input v-model="form.startup_command" type="textarea" placeholder='["/bin/sh", "-c"]' /></el-form-item><el-form-item label="启动参数（可选 JSON 字符串数组）"><el-input v-model="form.startup_args" type="textarea" /></el-form-item><el-form-item label="启用"><el-switch v-model="form.is_active" /></el-form-item></el-form><template #footer><el-button @click="dialog = false">取消</el-button><el-button type="primary" :loading="busy" @click="save">保存</el-button></template></el-dialog></main></template>
<style scoped>main{max-width:1300px;margin:40px auto;padding:0 20px}.el-table,.el-alert{margin-top:16px}.el-select{width:100%}</style>
