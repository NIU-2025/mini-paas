<script setup>
import { reactive, ref } from 'vue'
import { useRouter } from 'vue-router'
import { ElMessage } from 'element-plus'
import { login } from '../api/auth'
import { useUserStore } from '../stores/user'

const router = useRouter(), store = useUserStore(), busy = ref(false)
const form = reactive({ account: '', password: '' })
async function submit() {
  if (!form.account.trim() || !form.password) return ElMessage.warning('请填写账号和密码')
  busy.value = true
  try { const { data } = await login(form); store.setAuth(data.access_token, data.user); await router.push('/') }
  catch (error) { ElMessage.error(error.response?.status === 401 ? '账号或密码错误' : '登录失败，请检查网络或稍后重试') }
  finally { busy.value = false }
}
</script>
<template><main class="page"><el-card><h1>登录 Mini-PaaS</h1><el-form label-position="top" @submit.prevent="submit"><el-form-item label="用户名或邮箱"><el-input v-model="form.account" autocomplete="username" /></el-form-item><el-form-item label="密码"><el-input v-model="form.password" type="password" show-password autocomplete="current-password" @keyup.enter="submit" /></el-form-item><el-button type="primary" :loading="busy" @click="submit">登录</el-button></el-form><p><router-link to="/forgot-password">忘记密码？</router-link>　<router-link to="/register">注册账号</router-link></p></el-card></main></template>
<style scoped>.page{max-width:440px;margin:80px auto;padding:0 20px}h1{font-size:24px}</style>
