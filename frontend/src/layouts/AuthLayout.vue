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
  { icon: 'terminal', label: 'Web Terminal' },
]
</script>

<template>
  <main class="auth-layout">
    <section class="auth-brand" aria-label="Mini-PaaS 产品介绍">
      <div class="auth-brand-top">
        <BrandMark />
        <span>Mini-PaaS</span>
      </div>
      <div class="auth-story">
        <span class="auth-eyebrow">WORKSPACE CONSOLE</span>
        <h2>云原生算力管理平台</h2>
        <p>统一管理容器实例、计算资源与开发工作空间。</p>
        <ul class="capabilities">
          <li v-for="item in capabilities" :key="item.label">
            <span class="capability-icon">
              <svg v-if="item.icon === 'terminal'" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
                <rect x="3" y="4" width="18" height="16" rx="2" />
                <path d="m7 9 3 3-3 3m5 0h5" />
              </svg>
              <NavIcon v-else :name="item.icon" />
            </span>
            {{ item.label }}
          </li>
        </ul>
      </div>
    </section>
    <section class="auth-panel">
      <div class="mobile-brand"><BrandMark /><strong>Mini-PaaS</strong></div>
      <div class="auth-form">
        <h1>{{ title }}</h1>
        <p class="auth-description">{{ description }}</p>
        <slot />
      </div>
      <div class="auth-footer">Mini-PaaS 云工作空间</div>
    </section>
  </main>
</template>

<style>
.auth-layout {
  display: grid;
  grid-template-columns: 52% 48%;
  min-height: 100vh;
  min-height: 100dvh;
  background: var(--surface);
}
.auth-brand {
  display: flex;
  flex-direction: column;
  min-width: 0;
  padding: 40px clamp(36px, 6vw, 100px);
  background: #14243c;
  color: #f5f8ff;
  border-right: 1px solid #243955;
}
.auth-brand-top, .mobile-brand {
  display: flex;
  align-items: center;
  gap: 11px;
  font-size: 19px;
  font-weight: 700;
}
.auth-story {
  width: min(100%, 480px);
  margin: auto 0;
  padding: 40px 0;
}
.auth-story h2 {
  margin: 0;
  font-size: clamp(25px, 2.4vw, 36px);
  line-height: 1.4;
  color: #f5f8ff;
}
.auth-eyebrow { display: inline-block; margin-bottom: 18px; color: #a9c6ff; font-size: 11px; font-weight: 700; letter-spacing: .14em; }
.auth-story > p {
  margin: 16px 0 0;
  color: #c4d1e2;
  font-size: 14px;
  line-height: 1.8;
}
.capabilities {
  display: grid;
  gap: 18px;
  padding: 0;
  margin: 36px 0 0;
  list-style: none;
}
.capabilities li {
  display: flex;
  align-items: center;
  gap: 12px;
  color: #d5dfec;
  font-size: 14px;
}
.capability-icon {
  display: grid;
  place-items: center;
  width: 36px;
  height: 36px;
  border: 1px solid #385071;
  border-radius: var(--el-border-radius-base);
  background: #213957;
  color: #b3ceff;
}
.capability-icon svg {
  width: 19px;
  height: 19px;
}
.auth-panel {
  display: flex;
  flex-direction: column;
  min-width: 0;
  padding: 34px clamp(24px, 5vw, 72px) 28px;
}
.auth-form {
  width: min(100%, 400px);
  margin: auto;
  padding: 24px 0;
}
.auth-form h1 {
  margin: 0 0 9px;
  color: var(--text-primary);
  font-size: 29px;
  line-height: 1.35;
}
.auth-description {
  margin: 0 0 29px;
  color: var(--text-secondary);
  font-size: 14px;
  line-height: 1.7;
}
.auth-footer {
  text-align: center;
  color: var(--text-secondary);
  font-size: 12px;
}
.mobile-brand {
  display: none;
}
@media (max-width: 767px) {
  .auth-layout {
    display: block;
  }
  .auth-brand {
    display: none;
  }
  .auth-panel {
    min-height: 100vh;
    min-height: 100dvh;
    padding: 24px 22px;
  }
  .mobile-brand {
    display: flex;
    font-size: 17px;
  }
  .auth-form {
    padding: 36px 0;
  }
  .auth-form h1 {
    font-size: 26px;
  }
  .auth-footer {
    padding-top: 20px;
  }
}
@media (max-height: 700px) and (min-width: 768px) {
  .auth-brand {
    padding-top: 24px;
    padding-bottom: 24px;
  }
  .auth-story {
    padding: 20px 0;
  }
  .capabilities {
    gap: 10px;
    margin-top: 20px;
  }
  .auth-panel {
    padding-top: 20px;
    padding-bottom: 18px;
  }
  .auth-form {
    padding: 16px 0;
  }
  .auth-description {
    margin-bottom: 18px;
  }
  .auth-form .el-form-item {
    margin-bottom: 14px;
  }
}
</style>
