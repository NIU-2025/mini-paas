<script setup>
defineProps({ plan: { type: Object, required: true } })
</script>

<template>
  <section class="build-preview">
    <h3>{{ plan.display_name }}</h3>
    <p v-if="plan.description">{{ plan.description }}</p>
    <dl>
      <dt>基础镜像</dt><dd>{{ plan.base }} · {{ plan.platform }}</dd>
      <dt>来源与摘要</dt><dd>{{ plan.base_ref }}</dd>
      <dt>系统依赖</dt><dd>{{ plan.packages.join('、') }}</dd>
      <template v-if="plan.python"><dt>Python</dt><dd>{{ plan.python }} · {{ plan.uv_ref }}</dd></template>
      <template v-if="plan.node"><dt>Node.js</dt><dd>{{ plan.node }} · {{ plan.node_ref }}</dd></template>
      <dt>语言依赖</dt><dd>{{ plan.dependencies.join('、') || '无' }}</dd>
      <dt>SSH 支持</dt><dd>{{ plan.ssh ? '是' : '否' }}</dd>
      <dt>自动启用</dt><dd>{{ plan.auto_enable ? '是' : '否' }}</dd>
      <dt>构建器</dt><dd>{{ plan.builder }}</dd>
      <dt>资源上限</dt><dd>{{ plan.policy.cpu }} CPU · {{ plan.policy.memory }} 内存 · {{ plan.policy.disk }} 临时存储 · {{ plan.policy.timeout }} 秒</dd>
      <dt>目标地址</dt><dd>{{ plan.target_image_ref }}</dd>
      <dt>构建指纹</dt><dd>{{ plan.build_fingerprint }}</dd>
      <template v-if="plan.existing_digest"><dt>仓库已有</dt><dd>验证并扫描后登记 {{ plan.existing_digest }}</dd></template>
    </dl>
    <p>已通过参数校验。构建后执行漏洞扫描，{{ plan.policy.block_critical ? '严重漏洞将阻止登记' : '仅报告风险' }}。</p>
    <el-alert v-if="plan.steps.length" title="自定义命令将在构建环境中执行，请逐条核对。" type="warning" :closable="false" />
    <div v-for="(step, i) in plan.steps" :key="i">
      <strong>{{ i + 1 }}. {{ step.name }} · {{ step.shell }} · {{ step.timeout_seconds }} 秒</strong>
      <pre>{{ step.run }}</pre>
    </div>
  </section>
</template>

<style scoped>
.build-preview { font-size: 13px; overflow-wrap: anywhere; line-height: 1.7; }
h3 { margin-top: 0; }
dl { display: grid; grid-template-columns: max-content minmax(0,1fr); gap: 6px 14px; }
dt { color: var(--text-secondary); }
dd { margin: 0; }
pre { white-space: pre-wrap; background: var(--surface-muted); padding: 12px; border-radius: 8px; }
</style>
