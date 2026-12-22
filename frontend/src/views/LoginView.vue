<script setup>
import { reactive, ref } from 'vue'
import { useRouter } from 'vue-router'
import { ElMessage } from 'element-plus'
import { login } from '../api/auth'
import { useUserStore } from '../stores/user'
import AuthLayout from '../layouts/AuthLayout.vue'

const router = useRouter(), store = useUserStore(), busy = ref(false)
const form = reactive({ account: '', password: '' })
const errors = reactive({ account: '', password: '' })
async function submit() {
  if (busy.value) return
  errors.account = form.account.trim() ? '' : '请填写用户名或邮箱'
  errors.password = form.password ? '' : '请填写密码'
  if (errors.account || errors.password) return
  busy.value = true
  try { const { data } = await login(form); store.setAuth(data.access_token, data.user); await router.push('/') }
  catch (error) { ElMessage.error(error.response?.status === 401 ? '账号或密码错误' : '登录失败，请检查网络或稍后重试') }
  finally { busy.value = false }
}
</script>
<template>
  <AuthLayout title="欢迎回来" description="登录 Mini-PaaS，继续管理你的云工作空间。">
    <el-form label-position="top" @submit.prevent="submit">
      <el-form-item label="用户名或邮箱" :error="errors.account">
        <el-input v-model="form.account" placeholder="请输入用户名或邮箱" autocomplete="username" @input="errors.account = ''" />
      </el-form-item>
      <el-form-item label="密码" :error="errors.password">
        <el-input v-model="form.password" type="password" show-password placeholder="请输入密码" autocomplete="current-password" @input="errors.password = ''" @keyup.enter="submit" />
      </el-form-item>
      <router-link class="forgot-link" to="/forgot-password">忘记密码？</router-link>
      <el-button class="auth-submit" type="primary" :loading="busy" @click="submit">登录控制台 <span aria-hidden="true">→</span></el-button>
    </el-form>
    <p class="form-foot">还没有账号？ <router-link to="/register">立即注册</router-link></p>
  </AuthLayout>
</template>
