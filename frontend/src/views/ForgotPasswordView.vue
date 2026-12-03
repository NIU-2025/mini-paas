<script setup>
import { onUnmounted, reactive, ref } from 'vue'
import { useRouter } from 'vue-router'
import { ElMessage } from 'element-plus'
import { resetCode, resetPassword } from '../api/auth'
import { validCode, validEmail, validPassword } from '../utils/validation'

const router = useRouter(), form = reactive({ email: '', code: '', password: '', confirm: '' })
const seconds = ref(0), sending = ref(false), busy = ref(false)
let timer
onUnmounted(() => clearInterval(timer))
async function send() {
  if (!validEmail(form.email)) return ElMessage.warning('请输入有效的邮箱')
  sending.value = true
  try { await resetCode(form.email); seconds.value = 60; timer = setInterval(() => { if (--seconds.value <= 0) clearInterval(timer) }, 1000); ElMessage.success('如果邮箱符合条件，验证码将发送到邮箱') }
  catch { ElMessage.error('请求失败，请稍后重试') } finally { sending.value = false }
}
async function submit() {
  if (!validEmail(form.email) || !validCode(form.code)) return ElMessage.warning('请检查邮箱和六位验证码')
  if (!validPassword(form.password) || form.password !== form.confirm) return ElMessage.warning('密码须为 8–128 位且两次一致')
  busy.value = true
  try { await resetPassword({ email: form.email, code: form.code, new_password: form.password }); ElMessage.success('密码已修改，请重新登录'); await router.push('/login') }
  catch { ElMessage.error('重置失败，请检查验证码或稍后重试') } finally { busy.value = false }
}
</script>
<template><main class="page"><el-card><h1>重置密码</h1><el-form label-position="top" @submit.prevent="submit"><el-form-item label="邮箱"><el-input v-model="form.email" type="email" /></el-form-item><el-form-item label="验证码"><el-input v-model="form.code" maxlength="6"><template #append><el-button :disabled="seconds > 0" :loading="sending" @click="send">{{ seconds ? `${seconds} 秒后重发` : '获取验证码' }}</el-button></template></el-input></el-form-item><el-form-item label="新密码"><el-input v-model="form.password" type="password" show-password autocomplete="new-password" /></el-form-item><el-form-item label="确认新密码"><el-input v-model="form.confirm" type="password" show-password autocomplete="new-password" /></el-form-item><el-button type="primary" :loading="busy" @click="submit">重置密码</el-button><p><router-link to="/login">返回登录</router-link></p></el-form></el-card></main></template>
<style scoped>.page{max-width:480px;margin:48px auto;padding:0 20px}h1{font-size:24px}</style>
