<script setup>
import { nextTick, reactive, ref } from 'vue'
import { plan } from '../../api/imageBuilds'
import { buildRequestIssue, collectBuildSteps } from '../../utils/imageBuilds'

const props = defineProps({ capabilities: { type: Object, required: true } })
const emit = defineEmits(['planned'])
const busy = ref(false)
const expanded = ref([])
const issue = ref(null)
const advanced = ref(null)
const form = reactive({
  base: 'ubuntu', tag: '', ssh: false, enable: false, display: '', description: '',
  system: [], python: false, node: false, pythonVersion: '', nodeVersion: '', pip: [], npm: [], steps: []
})

function dependencies(items, separator) {
  return items.map(item => {
    const pos = item.lastIndexOf(separator)
    return pos > 0 ? { name: item.slice(0, pos), version: item.slice(pos + separator.length) } : { name: item }
  })
}

async function showIssue(problem) {
  issue.value = problem
  if (!problem.advanced && !problem.number) return
  expanded.value = ['advanced']
  await nextTick()
  const row = advanced.value?.querySelector('[data-step-error]')
  if (row) {
    const selector = { name: 'input', run: 'textarea', timeout_seconds: 'input[role="spinbutton"]' }[problem.field]
    if (selector) row.querySelector(selector)?.focus({ preventScroll: true })
    row.scrollIntoView({ block: 'nearest' })
  }
}

async function submit() {
  if (busy.value) return
  issue.value = null
  const { steps, rowNumbers, error } = collectBuildSteps(form.steps)
  if (error) return showIssue(error)
  const runtimes = ['python', 'node'].filter(name => form[name]).map(name => ({
    name, version: form[name + 'Version'].trim() || null
  }))
  busy.value = true
  try {
    const { data } = await plan({
      base_image: { name: form.base, version: form.tag || null },
      features: { ssh: form.ssh }, system_packages: form.system, runtimes,
      python_packages: form.python ? dependencies(form.pip, '==') : [],
      npm_packages: form.node ? dependencies(form.npm, '@') : [],
      custom_steps: steps,
      metadata: { display_name: form.display.trim() || null, description: form.description.trim() || null, auto_enable: form.enable }
    })
    emit('planned', data)
  } catch (error) {
    showIssue(buildRequestIssue(error, rowNumbers, runtimes))
  } finally { busy.value = false }
}
</script>

<template>
  <el-form label-position="top" :disabled="busy" @submit.prevent="submit" @input="issue = null" @change="issue = null">
    <div class="build-step"><b>01</b><div><strong>基础镜像</strong><p>选择基础环境并填写构建后展示的信息。</p></div></div>
    <el-form-item label="展示名称"><el-input v-model="form.display" placeholder="留空时自动生成" maxlength="100" /></el-form-item>
    <div class="pair">
      <el-form-item label="基础镜像">
        <el-select v-model="form.base" @change="form.tag = ''">
          <el-option v-for="(_, name) in capabilities.bases" :key="name" :value="name" />
        </el-select>
      </el-form-item>
      <el-form-item label="版本">
        <el-select v-model="form.tag" clearable :placeholder="capabilities.bases[form.base][0]">
          <el-option v-for="tag in capabilities.bases[form.base]" :key="tag" :value="tag" />
        </el-select>
      </el-form-item>
    </div>
    <div class="build-step"><b>02</b><div><strong>运行环境与依赖</strong><p>选择系统包、语言运行时和应用依赖。</p></div></div>
    <el-form-item label="系统依赖">
      <el-select v-model="form.system" multiple filterable allow-create default-first-option placeholder="选择或输入包名，按回车添加">
        <el-option v-for="item in ['git','curl','vim','wget','build-essential']" :key="item" :value="item" />
      </el-select>
    </el-form-item>
    <div class="pair">
      <el-form-item label="支持 SSH"><el-switch v-model="form.ssh" /></el-form-item>
      <el-form-item label="登记后自动启用"><el-switch v-model="form.enable" /></el-form-item>
    </div>
    <div v-for="runtime in ['python', 'node']" :key="runtime">
      <el-form-item :label="runtime === 'python' ? 'Python 环境' : 'Node.js 环境'">
        <el-switch v-model="form[runtime]" />
        <el-input v-if="form[runtime]" v-model="form[runtime + 'Version']" class="version" :placeholder="'默认版本 ' + capabilities[runtime]" />
      </el-form-item>
      <el-form-item v-if="form[runtime]" :label="runtime === 'python' ? 'pip 依赖' : 'npm 依赖'">
        <el-select v-model="form[runtime === 'python' ? 'pip' : 'npm']" multiple filterable allow-create default-first-option
                   :placeholder="runtime === 'python' ? '例如 fastapi 或 fastapi==0.115.12，按回车添加' : '例如 vite 或 vite@6.3.5，按回车添加'" />
      </el-form-item>
    </div>
    <div class="build-step"><b>03</b><div><strong>构建配置与预览</strong><p>提交后查看解析后的方案，并按现有流程确认。</p></div></div>
    <el-collapse v-model="expanded">
      <el-collapse-item name="advanced" title="高级设置 · 自定义 Shell 与镜像说明">
        <el-input v-model="form.description" placeholder="镜像说明" maxlength="500" />
        <el-alert type="warning" :closable="false" title="请勿填写密码、密钥或访问令牌。命令将完整展示并留存审批记录。" />
        <div ref="advanced">
          <section v-for="(step, i) in form.steps" :key="i" :data-step-error="issue?.number === i + 1 ? '' : null">
            <strong>自定义步骤 {{ i + 1 }}</strong>
            <el-alert v-if="issue?.number === i + 1" type="error" :title="issue.message" :closable="false" />
            <el-input v-model="step.name" placeholder="步骤用途" maxlength="100" />
            <el-input v-model="step.run" type="textarea" :rows="4" maxlength="4096" placeholder="输入完整命令" />
            <div class="page-actions">
              <el-select v-model="step.shell" style="width:100px"><el-option value="bash" /><el-option value="sh" /></el-select>
              <el-input-number v-model="step.timeout_seconds" :min="1" :max="900" /> 秒
              <el-button link type="danger" @click="form.steps.splice(i, 1); issue = null">删除步骤</el-button>
            </div>
          </section>
        </div>
        <el-button :disabled="form.steps.length >= capabilities.custom_steps" @click="form.steps.push({ name: '', run: '', shell: 'bash', timeout_seconds: 300 })">添加步骤</el-button>
      </el-collapse-item>
    </el-collapse>
    <el-alert v-if="issue && (!issue.number || !expanded.length)" type="error" :title="issue.message" :closable="false" />
    <el-button type="primary" native-type="submit" :loading="busy">{{ busy ? '正在解析版本与检查重复' : '生成构建方案' }}</el-button>
  </el-form>
</template>

<style scoped>
.pair { display: grid; grid-template-columns: repeat(2,minmax(0,1fr)); gap: var(--panel-gap); }
.build-step { display:flex; gap:12px; align-items:flex-start; margin:18px 0; }
.build-step b { display:grid; place-items:center; flex:none; width:32px; height:32px; border-radius:9px; color:var(--primary); background:var(--primary-soft); font-size:12px; }
.build-step strong { color:var(--text-primary); }
.build-step p { margin:4px 0 0; color:var(--text-secondary); font-size:12px; }
.version { margin-left: 12px; flex: 1; }
section { display: grid; gap: 10px; margin-bottom: 12px; }
.el-alert, .el-collapse { margin-bottom: var(--panel-gap); }
.el-alert { margin-top: 12px; }
</style>
