<script setup>
import { onUnmounted, reactive, ref } from 'vue'
import { ElMessage } from 'element-plus'
import { registrationCode, register } from '../api/auth'
import { validCode, validEmail, validPassword, validUsername } from '../utils/validation'
import AuthLayout from '../layouts/AuthLayout.vue'

const form = reactive({ username: '', email: '', code: '', password: '', confirm: '' })
const busy = ref(false), sending = ref(false), seconds = ref(0), result = ref(null)
const errors = reactive({ username: '', email: '', code: '', password: '', confirm: '' })
let timer
onUnmounted(() => clearInterval(timer))
async function send() {
  if (sending.value || seconds.value > 0) return
  if (!validEmail(form.email)) { errors.email = '请输入有效的邮箱'; return }
  sending.value = true
  try { await registrationCode(form.email); seconds.value = 60; timer = setInterval(() => { if (--seconds.value <= 0) clearInterval(timer) }, 1000); ElMessage.success('如果邮箱可以注册，验证码将发送到邮箱') }
  catch { ElMessage.error('请求失败，请稍后重试') } finally { sending.value = false }
}
async function submit() {
  if (busy.value) return
  errors.username = validUsername(form.username) ? '' : '请输入有效用户名（小写字母、数字或连字符）'
  errors.email = validEmail(form.email) ? '' : '请输入有效邮箱'
  errors.code = validCode(form.code) ? '' : '请输入六位验证码'
  errors.password = validPassword(form.password) ? '' : '密码须为 8–128 位'
  errors.confirm = form.password === form.confirm && form.confirm ? '' : '两次密码不一致'
  if (Object.values(errors).some(Boolean)) return
  busy.value = true
  try { const { data } = await register({ username: form.username, email: form.email, code: form.code, password: form.password }); result.value = data; form.password = ''; form.confirm = ''; form.code = '' }
  catch (error) { ElMessage.error(error.response?.status === 409 ? '用户名或邮箱不可用' : '注册失败，请检查验证码或稍后重试') } finally { busy.value = false }
}
</script>
<template><AuthLayout title="创建您的账号" description="注册 Mini-PaaS，开始使用您的云工作空间。"><template v-if="result"><el-alert :title="`注册成功，工作空间状态：${result.namespace_status}`" :type="result.namespace_status === 'failed' ? 'warning' : 'success'" :closable="false" /><p v-if="result.namespace_status === 'pending'">工作空间正在初始化。</p><p v-if="result.namespace_status === 'failed'">工作空间初始化失败，请联系管理员处理。</p><p class="form-foot"><router-link to="/login">前往登录 →</router-link></p></template><el-form v-else label-position="top" @submit.prevent="submit"><el-form-item label="用户名（注册后不可修改）" :error="errors.username"><el-input v-model="form.username" maxlength="63" placeholder="小写字母、数字或连字符" @input="errors.username = ''" /></el-form-item><el-form-item label="邮箱" :error="errors.email"><el-input v-model="form.email" type="email" placeholder="请输入邮箱" @input="errors.email = ''" /></el-form-item><el-form-item label="邮箱验证码" :error="errors.code"><el-input v-model="form.code" maxlength="6" placeholder="请输入六位验证码" @input="errors.code = ''"><template #append><el-button :disabled="seconds > 0" :loading="sending" @click="send">{{ seconds ? `${seconds} 秒后重发` : '获取验证码' }}</el-button></template></el-input></el-form-item><el-form-item label="密码" :error="errors.password"><el-input v-model="form.password" type="password" show-password placeholder="至少 8 位" autocomplete="new-password" @input="errors.password = ''" /></el-form-item><el-form-item label="确认密码" :error="errors.confirm"><el-input v-model="form.confirm" type="password" show-password placeholder="再次输入密码" autocomplete="new-password" @input="errors.confirm = ''" /></el-form-item><el-button class="auth-submit" type="primary" :loading="busy" @click="submit">注册</el-button><p class="form-foot">已有账号？ <router-link to="/login">返回登录 →</router-link></p></el-form></AuthLayout></template>
