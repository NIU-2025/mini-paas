<script setup>
import { onUnmounted, reactive, ref } from 'vue'
import { useRouter } from 'vue-router'
import { ElMessage } from 'element-plus'
import { resetCode, resetPassword } from '../api/auth'
import { validCode, validEmail, validPassword } from '../utils/validation'
import AuthLayout from '../layouts/AuthLayout.vue'

const router = useRouter(), form = reactive({ email: '', code: '', password: '', confirm: '' })
const seconds = ref(0), sending = ref(false), busy = ref(false)
const errors = reactive({ email: '', code: '', password: '', confirm: '' })
let timer
onUnmounted(() => clearInterval(timer))
async function send() {
  if (sending.value || seconds.value > 0) return
  if (!validEmail(form.email)) { errors.email = '请输入有效的邮箱'; return }
  sending.value = true
  try { await resetCode(form.email); seconds.value = 60; timer = setInterval(() => { if (--seconds.value <= 0) clearInterval(timer) }, 1000); ElMessage.success('如果邮箱符合条件，验证码将发送到邮箱') }
  catch { ElMessage.error('请求失败，请稍后重试') } finally { sending.value = false }
}
async function submit() {
  if (busy.value) return
  errors.email = validEmail(form.email) ? '' : '请输入有效邮箱'
  errors.code = validCode(form.code) ? '' : '请输入六位验证码'
  errors.password = validPassword(form.password) ? '' : '密码须为 8–128 位'
  errors.confirm = form.password === form.confirm && form.confirm ? '' : '两次密码不一致'
  if (Object.values(errors).some(Boolean)) return
  busy.value = true
  try { await resetPassword({ email: form.email, code: form.code, new_password: form.password }); ElMessage.success('密码已修改，请重新登录'); await router.push('/login') }
  catch { ElMessage.error('重置失败，请检查验证码或稍后重试') } finally { busy.value = false }
}
</script>
<template><AuthLayout title="重置密码" description="输入注册邮箱和验证码，设置您的新密码。"><el-form label-position="top" @submit.prevent="submit"><el-form-item label="邮箱" :error="errors.email"><el-input v-model="form.email" type="email" placeholder="请输入注册邮箱" @input="errors.email = ''" /></el-form-item><el-form-item label="验证码" :error="errors.code"><el-input v-model="form.code" maxlength="6" placeholder="请输入六位验证码" @input="errors.code = ''"><template #append><el-button :disabled="seconds > 0" :loading="sending" @click="send">{{ seconds ? `${seconds} 秒后重发` : '获取验证码' }}</el-button></template></el-input></el-form-item><el-form-item label="新密码" :error="errors.password"><el-input v-model="form.password" type="password" show-password placeholder="至少 8 位" autocomplete="new-password" @input="errors.password = ''" /></el-form-item><el-form-item label="确认新密码" :error="errors.confirm"><el-input v-model="form.confirm" type="password" show-password placeholder="再次输入密码" autocomplete="new-password" @input="errors.confirm = ''" /></el-form-item><el-button class="auth-submit" type="primary" :loading="busy" @click="submit">重置密码</el-button><p class="form-foot"><router-link to="/login">← 返回登录</router-link></p></el-form></AuthLayout></template>
