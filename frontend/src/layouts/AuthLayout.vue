<script setup>
import BrandMark from '../components/BrandMark.vue'
import NavIcon from '../components/NavIcon.vue'

defineProps({
  title: { type: String, required: true },
  description: { type: String, default: '' },
})

const capabilities = [
  { icon: 'instances', label: '容器实例管理' },
  { icon: 'overview', label: '资源配额管理' },
  { icon: 'monitoring', label: '集群资源监控' },
  { icon: 'terminal', label: 'Agent/RAG 自动化' },
]
</script>

<template>
  <main class="auth-layout">
    <section class="auth-brand" aria-label="Mini-PaaS 产品介绍">
      <div class="auth-brand-top">
        <BrandMark />
        <span>Mini-PaaS</span>
        <em>CONSOLE</em>
      </div>
      <div class="auth-story">
        <span class="auth-eyebrow">WORKSPACE CONSOLE / 01</span>
        <h2>让算力与资源触手可及</h2>
        <p>统一管理容器实例、计算资源与开发工作空间。让算力使用、资源申请和监控运维变得简单。</p>
        <ul class="capabilities">
          <li v-for="(item, index) in capabilities" :key="item.label">
            <span class="capability-icon">
              <svg v-if="item.icon === 'terminal'" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
                <rect x="3" y="4" width="18" height="16" rx="2" />
                <path d="m7 9 3 3-3 3m5 0h5" />
              </svg>
              <NavIcon v-else :name="item.icon" />
            </span>
            <span class="capability-copy">{{ item.label }}<small>{{ String(index + 1).padStart(2, '0') }}</small></span>
          </li>
        </ul>
      </div>
      <div class="auth-brand-foot">
        <span>KUBERNETES NATIVE</span><i></i><span>AI ASSISTANT</span><i></i><span>RAG KNOWLEDGE</span>
      </div>
    </section>
    <section class="auth-panel">
      <div class="mobile-brand"><BrandMark /><strong>Mini-PaaS</strong></div>
      <div class="auth-form">
        <span class="auth-form-eyebrow">MINI-PAAS / SECURE ACCESS</span>
        <h1>{{ title }}</h1>
        <p class="auth-description">{{ description }}</p>
        <slot />
      </div>
      <div class="auth-footer">Mini-PaaS 云工作空间 · 基于 Kubernetes 构建</div>
    </section>
  </main>
</template>

<style scoped>
.auth-layout {
  display: grid;
  grid-template-columns: 52% 48%;
  min-height: 100vh;
  min-height: 100dvh;
}
.auth-brand {
  position: relative;
  display: flex;
  flex-direction: column;
  min-width: 0;
  overflow: hidden;
  padding: 40px clamp(36px, 6vw, 100px);
  background: linear-gradient(158deg, #101633 0%, #1c2457 56%, #103f4c 100%);
  color: #f5f8ff;
}
.auth-brand::before {
  content: '';
  position: absolute;
  inset: -18% -20% auto 20%;
  height: 78%;
  background: radial-gradient(closest-side, rgb(105 88 255 / 38%), transparent 75%);
  pointer-events: none;
}
.auth-brand::after {
  content: '';
  position: absolute;
  inset: 0;
  background-image:
    radial-gradient(620px 420px at 88% 88%, rgb(0 184 169 / 26%), transparent 72%),
    linear-gradient(rgb(255 255 255 / 3%) 1px, transparent 1px),
    linear-gradient(90deg, rgb(255 255 255 / 3%) 1px, transparent 1px);
  background-size: auto, 38px 38px, 38px 38px;
  pointer-events: none;
}
.auth-brand > * { position: relative; z-index: 1; }
.auth-brand-top {
  display: flex;
  align-items: center;
  gap: 11px;
  font-family: var(--font-display);
  font-size: 19px;
  font-weight: 700;
  letter-spacing: -.03em;
}
.auth-brand-top em {
  font-family: var(--font-mono);
  font-style: normal;
  font-size: 10px;
  font-weight: 600;
  letter-spacing: .18em;
  color: #8ef2e2;
  border: 1px solid rgb(142 242 226 / 32%);
  border-radius: 999px;
  padding: 4px 9px;
  margin-left: 4px;
}
.auth-story {
  width: min(100%, 500px);
  margin: auto 0;
  padding: 40px 0;
}
.auth-story h2 {
  margin: 0;
  font-family: var(--font-display);
  font-size: clamp(32px, 3.4vw, 52px);
  font-weight: 700;
  line-height: 1.32;
  letter-spacing: -.045em;
  color: #fbfcff;
}
.auth-eyebrow {
  display: inline-block;
  margin-bottom: 22px;
  color: #8ef2e2;
  font-family: var(--font-mono);
  font-size: 11px;
  font-weight: 600;
  letter-spacing: .16em;
}
.auth-story > p {
  margin: 20px 0 0;
  color: #c3cde8;
  font-size: 15px;
  line-height: 1.85;
  max-width: 420px;
}
.capabilities {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 12px;
  padding: 0;
  margin: 40px 0 0;
  list-style: none;
}
.capabilities li {
  display: flex;
  align-items: center;
  gap: 12px;
  padding: 13px;
  color: #eef2ff;
  font-size: 13.5px;
  font-weight: 600;
  background: rgb(255 255 255 / 5%);
  border: 1px solid rgb(255 255 255 / 10%);
  border-radius: 14px;
  backdrop-filter: blur(6px);
  transition: background-color .2s ease, transform .2s ease, border-color .2s ease;
}
.capabilities li:hover {
  background: rgb(255 255 255 / 9%);
  border-color: rgb(142 242 226 / 28%);
  transform: translateY(-2px);
}
.capability-icon {
  display: grid;
  place-items: center;
  flex: none;
  width: 38px;
  height: 38px;
  border: 1px solid rgb(255 255 255 / 12%);
  border-radius: 10px;
  background: linear-gradient(140deg, rgb(105 88 255 / 46%), rgb(0 184 169 / 24%));
  color: #a9f3e7;
}
.capability-icon svg { width: 19px; height: 19px; }
.capability-copy { display: flex; flex-direction: column; gap: 3px; min-width: 0; }
.capability-copy small {
  font-family: var(--font-mono);
  font-size: 10px;
  font-weight: 500;
  letter-spacing: .1em;
  color: #8b96bb;
}
.auth-brand-foot {
  display: flex;
  align-items: center;
  gap: 12px;
  flex-wrap: wrap;
  font-family: var(--font-mono);
  font-size: 10px;
  letter-spacing: .12em;
  color: #8b96bb;
}
.auth-brand-foot i { width: 3px; height: 3px; border-radius: 50%; background: #8ef2e2; }
.auth-panel {
  display: flex;
  flex-direction: column;
  min-width: 0;
  padding: 34px clamp(24px, 5vw, 72px) 28px;
}
.auth-form {
  position: relative;
  overflow: hidden;
  width: min(100%, 440px);
  margin: auto;
  padding: 38px 36px 34px;
  background: var(--surface);
  border: 1px solid var(--border);
  border-radius: 22px;
  box-shadow: var(--float-shadow);
}
.auth-form::before {
  content: '';
  position: absolute;
  inset: 0 0 auto;
  height: 3px;
  background: linear-gradient(90deg, var(--primary), var(--accent));
}
.auth-form-eyebrow {
  display: block;
  margin-bottom: 14px;
  font-family: var(--font-mono);
  font-size: 10px;
  font-weight: 600;
  letter-spacing: .14em;
  color: var(--primary);
}
.auth-form h1 {
  margin: 0 0 9px;
  color: var(--text-primary);
  font-family: var(--font-display);
  font-size: 31px;
  font-weight: 700;
  letter-spacing: -.035em;
  line-height: 1.3;
}
.auth-description {
  margin: 0 0 30px;
  color: var(--text-secondary);
  font-size: 14.5px;
  line-height: 1.7;
}
.auth-footer {
  text-align: center;
  color: var(--text-disabled);
  font-size: 12px;
  letter-spacing: .02em;
}
.mobile-brand { display: none; align-items: center; gap: 11px; font-size: 17px; font-weight: 700; font-family: var(--font-display); }
@media (max-width: 767px) {
  .auth-layout { display: block; }
  .auth-brand { display: none; }
  .auth-panel { min-height: 100vh; min-height: 100dvh; padding: 22px 18px; }
  .mobile-brand { display: flex; margin-bottom: 20px; }
  .auth-form { padding: 30px 22px 28px; border-radius: 20px; }
  .auth-form h1 { font-size: 27px; }
  .auth-footer { padding-top: 22px; }
}
@media (max-height: 700px) and (min-width: 768px) {
  .auth-brand { padding-top: 24px; padding-bottom: 24px; }
  .auth-story { padding: 20px 0; }
  .capabilities { gap: 10px; margin-top: 22px; }
  .auth-panel { padding-top: 20px; padding-bottom: 18px; }
  .auth-form { padding: 26px 30px 24px; }
  .auth-description { margin-bottom: 20px; }
  .auth-form :deep(.el-form-item) { margin-bottom: 14px; }
}
</style>
