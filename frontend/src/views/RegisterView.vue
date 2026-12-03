<script setup>
import { onUnmounted, reactive, ref } from 'vue'
import { ElMessage } from 'element-plus'
import { registrationCode, register } from '../api/auth'
import { validCode, validEmail, validPassword, validUsername } from '../utils/validation'

const form = reactive({ username: '', email: '', code: '', password: '', confirm: '' })
const busy = ref(false), sending = ref(false), seconds = ref(0), result = ref(null)
let timer
onUnmounted(() => clearInterval(timer))
async function send() {
  if (!validEmail(form.email)) return ElMessage.warning('请输入有效的邮箱')
  sending.value = true
  try { await registrationCode(form.email); seconds.value = 60; timer = setInterval(() => { if (--seconds.value <= 0) clearInterval(timer) }, 1000); ElMessage.success('如果邮箱可以注册，验证码将发送到邮箱') }
  catch { ElMessage.error('请求失败，请稍后重试') } finally { sending.value = false }
}
async function submit() {
  if (!validUsername(form.username)) return ElMessage.warning('用户名须为 1–63 位小写字母、数字或连字符，且不能使用保留名称')
  if (!validEmail(form.email) || !validCode(form.code)) return ElMessage.warning('请检查邮箱和六位验证码')
  if (!validPassword(form.password) || form.password !== form.confirm) return ElMessage.warning('密码须为 8–128 位且两次一致')
  busy.value = true
  try { const { data } = await register({ username: form.username, email: form.email, code: form.code, password: form.password }); result.value = data; form.password = ''; form.confirm = ''; form.code = '' }
  catch (error) { ElMessage.error(error.response?.status === 409 ? '用户名或邮箱不可用' : '注册失败，请检查验证码或稍后重试') } finally { busy.value = false }
}
</script>
<template><main class="page"><el-card><h1>注册 Mini-PaaS</h1><template v-if="result"><p>注册成功，工作空间状态：{{ result.namespace_status }}</p><p v-if="result.namespace_status === 'pending'">工作空间正在初始化。</p><p v-if="result.namespace_status === 'failed'">工作空间初始化失败，请联系管理员处理。</p><router-link to="/login">前往登录</router-link></template><el-form v-else label-position="top" @submit.prevent="submit"><el-form-item label="用户名（注册后不可修改）"><el-input v-model="form.username" maxlength="63" /></el-form-item><el-form-item label="邮箱"><el-input v-model="form.email" type="email" /></el-form-item><el-form-item label="邮箱验证码"><el-input v-model="form.code" maxlength="6"><template #append><el-button :disabled="seconds > 0" :loading="sending" @click="send">{{ seconds ? `${seconds} 秒后重发` : '获取验证码' }}</el-button></template></el-input></el-form-item><el-form-item label="密码"><el-input v-model="form.password" type="password" show-password autocomplete="new-password" /></el-form-item><el-form-item label="确认密码"><el-input v-model="form.confirm" type="password" show-password autocomplete="new-password" /></el-form-item><el-button type="primary" :loading="busy" @click="submit">注册</el-button><p>已有账号？<router-link to="/login">登录</router-link></p></el-form></el-card></main></template>
<style scoped>.page{max-width:480px;margin:48px auto;padding:0 20px}h1{font-size:24px}</style>
