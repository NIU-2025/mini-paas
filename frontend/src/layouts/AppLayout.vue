<script setup>
import SystemNotices from '../components/SystemNotices.vue'
import { computed, nextTick, onMounted, onUnmounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { useUserStore } from '../stores/user'
import { useLayoutStore } from '../stores/layout'
import { navigationFor, pageTitle } from '../utils/navigation'
import BrandMark from '../components/BrandMark.vue'
import NavIcon from '../components/NavIcon.vue'

const user = useUserStore(), layout = useLayoutStore(), route = useRoute(), router = useRouter()
const drawer = ref(false)
const mobileMenu = ref(null), sidebar = ref(null)
const media = window.matchMedia('(max-width: 767px)')
const mobile = ref(media.matches)
function updateViewport(event) { mobile.value = event.matches; if (!event.matches) drawer.value = false }
function onKeydown(event) {
  if (!mobile.value || !drawer.value) return
  if (event.key === 'Escape') { event.preventDefault(); drawer.value = false; return }
  if (event.key !== 'Tab') return
  const links = [...sidebar.value.querySelectorAll('a[href], button:not([disabled]), [tabindex]:not([tabindex="-1"])')]
    .filter(element => element.getClientRects().length)
  if (!links.length) { event.preventDefault(); return }
  const first = links[0], last = links[links.length - 1]
  if (event.shiftKey && (document.activeElement === first || !sidebar.value.contains(document.activeElement))) {
    event.preventDefault(); last.focus()
  } else if (!event.shiftKey && (document.activeElement === last || !sidebar.value.contains(document.activeElement))) {
    event.preventDefault(); first.focus()
  }
}
onMounted(() => { media.addEventListener('change', updateViewport); window.addEventListener('keydown', onKeydown); window.addEventListener('resize', layout.syncViewport) })
onUnmounted(() => { media.removeEventListener('change', updateViewport); window.removeEventListener('keydown', onKeydown); window.removeEventListener('resize', layout.syncViewport) })
watch(drawer, async open => {
  await nextTick()
  if (open) sidebar.value?.querySelector('a[href]')?.focus()
  else if (mobile.value) mobileMenu.value?.focus()
})
const groups = computed(() => navigationFor(user.hasRole('admin')))
const title = computed(() => pageTitle(route.path))
watch(() => route.path, () => { drawer.value = false })
function logout() { drawer.value = false; user.logout(); router.push('/login') }
</script>
<template>
  <div class="console-shell" :class="{ 'is-collapsed': layout.collapsed, 'drawer-open': drawer }">
    <button v-if="drawer" class="drawer-backdrop" tabindex="-1" aria-label="关闭导航菜单" @click="drawer = false">
    </button>
    <aside id="main-navigation" ref="sidebar" class="sidebar" aria-label="主导航" :role="mobile && drawer ? 'dialog' : undefined" :aria-modal="mobile && drawer ? 'true' : undefined" :inert="mobile && !drawer">
      <router-link to="/" class="sidebar-brand">
        <BrandMark />
        <span class="brand-text">Mini-PaaS <small>云工作空间</small>
        </span>
      </router-link>
      <div class="sidebar-scroll">
        <div v-for="group in groups" :key="group.title" class="nav-group">
          <div class="nav-caption">{{ group.title }}</div>
          <el-tooltip v-for="item in group.items" :key="item.to" :content="item.label" placement="right" :disabled="!layout.collapsed || drawer">
            <router-link class="nav-link" :class="{ active: route.path === item.to }" :to="item.to" :aria-label="item.label" :aria-current="route.path === item.to ? 'page' : undefined">
              <NavIcon :name="item.icon" />
              <span class="nav-label">{{ item.label }}</span>
              <span v-if="route.path === item.to" class="nav-current">
              </span>
            </router-link>
          </el-tooltip>
        </div>
      </div>
      <div class="sidebar-account">
        <span class="avatar">{{ (user.user?.username || 'U').slice(0, 1).toUpperCase() }}</span>
        <div class="account-copy">
          <strong>{{ user.user?.username }}</strong>
          <small>{{ user.hasRole('admin') ? '管理员' : '工作空间用户' }}</small>
        </div>
      </div>
    </aside>
    <div class="console-main" :inert="mobile && drawer">
      <header class="topbar">
        <div class="topbar-start">
          <button class="icon-button menu-desktop" :aria-label="layout.collapsed ? '展开侧边栏' : '折叠侧边栏'" @click="layout.toggle()">
            <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7">
              <path d="M4 6h16M4 12h16M4 18h16"/>
            </svg>
          </button>
          <button ref="mobileMenu" class="icon-button menu-mobile" aria-label="打开导航菜单" aria-controls="main-navigation" :aria-expanded="drawer" @click="drawer = true">
            <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7">
              <path d="M4 6h16M4 12h16M4 18h16"/>
            </svg>
          </button>
          <span class="breadcrumb-parent">工作台</span>
          <span class="breadcrumb-separator">/</span>
          <strong class="breadcrumb-current">{{ title }}</strong>
        </div>
        <div class="topbar-end">
          <SystemNotices v-if="user.hasRole('admin')" />
          <span class="workspace-label"  :title="user.hasRole('admin') ? '管理员' : (user.namespaceName || '工作空间')">{{ user.hasRole('admin') ? '管理员' : (user.namespaceName || '工作空间') }}</span>
          <el-dropdown trigger="click">
            <button class="user-menu" aria-label="用户菜单">
              <span class="avatar avatar-small">{{ (user.user?.username || 'U').slice(0, 1).toUpperCase() }}</span>
              <span :title="user.user?.username">{{ user.user?.username }}</span>
              <span class="chevron">⌄</span>
            </button>
            <template #dropdown>
              <el-dropdown-menu>
                <el-dropdown-item disabled>{{ user.user?.email }}</el-dropdown-item>
                <el-dropdown-item @click="$router.push('/model-services')">模型服务</el-dropdown-item>
                <el-dropdown-item divided @click="logout">退出登录</el-dropdown-item>
              </el-dropdown-menu>
            </template>
          </el-dropdown>
        </div>
      </header>
      <div class="content-scroll" :class="{ 'viewport-layout': route.meta.viewportLayout, 'full-bleed': route.meta.fullBleed }">
        <div class="content-inner">
          <slot />
        </div>
        <footer v-if="!route.meta.viewportLayout" class="console-footer">
          <span>Mini-PaaS</span>
          <span>云工作空间管理平台</span>
        </footer>
      </div>
    </div>
  </div>
</template>
<style scoped>
.console-shell {
  height: 100vh;
  height: 100dvh;
  display: flex;
  overflow: hidden;
  background-color: var(--app-bg);
  background-image:
    radial-gradient(900px 520px at 20% -8%, rgb(91 76 240 / 9%), transparent 70%),
    radial-gradient(760px 460px at 94% 2%, rgb(0 184 169 / 8%), transparent 72%),
    linear-gradient(rgb(21 27 53 / 2%) 1px, transparent 1px),
    linear-gradient(90deg, rgb(21 27 53 / 2%) 1px, transparent 1px);
  background-size: auto, auto, 34px 34px, 34px 34px;
}
.sidebar {
  position: relative;
  width: 248px;
  flex: none;
  display: flex;
  flex-direction: column;
  overflow: hidden;
  background: linear-gradient(166deg, var(--sidebar-bg) 0%, var(--sidebar-bg-2) 100%);
  color: var(--sidebar-text);
  border-right: 1px solid var(--sidebar-line);
  box-shadow: 14px 0 40px -30px rgb(10 16 40 / 80%);
  transition: width .2s;
  z-index: 20;
}
.sidebar::before {
  content: '';
  position: absolute;
  inset: -140px -90px auto;
  height: 320px;
  background: radial-gradient(closest-side, rgb(91 76 240 / 28%), transparent);
  pointer-events: none;
}
.sidebar-brand {
  position: relative;
  z-index: 1;
  height: 72px;
  display: flex;
  align-items: center;
  gap: 11px;
  padding: 0 20px;
  text-decoration: none;
  color: #f7f8ff;
  font-family: var(--font-display);
  font-size: 18px;
  font-weight: 700;
  letter-spacing: -.035em;
  border-bottom: 1px solid var(--sidebar-line);
  white-space: nowrap;
}
.brand-text small {
  display: block;
  color: var(--sidebar-muted);
  font-family: var(--font-body);
  font-size: 9.5px;
  font-weight: 600;
  letter-spacing: .13em;
  margin-top: 3px;
}
.sidebar-scroll {
  position: relative;
  z-index: 1;
  flex: 1;
  overflow-y: auto;
  overflow-x: hidden;
  padding: 22px 12px;
}
.nav-group + .nav-group { margin-top: 28px; }
.nav-caption {
  font-size: 10px;
  color: var(--sidebar-muted);
  font-weight: 700;
  letter-spacing: .14em;
  text-transform: uppercase;
  padding: 0 13px;
  margin-bottom: 10px;
  white-space: nowrap;
}
.nav-link {
  position: relative;
  display: flex;
  align-items: center;
  gap: 12px;
  min-height: 44px;
  margin: 3px 0;
  padding: 0 13px;
  border-radius: 10px;
  color: var(--sidebar-text);
  text-decoration: none;
  font-size: 14px;
  font-weight: 500;
  white-space: nowrap;
  transition: background-color .16s ease, color .16s ease, transform .16s ease, box-shadow .16s ease;
}
.nav-link .nav-icon { width: 19px; height: 19px; flex-shrink: 0; }
.nav-link:hover { background: var(--sidebar-hover); color: #fff; transform: translateX(2px); }
.nav-link.active {
  background: linear-gradient(90deg, rgb(91 76 240 / 44%), rgb(91 76 240 / 10%));
  color: #fff;
  font-weight: 600;
  box-shadow: inset 0 0 0 1px rgb(139 128 245 / 26%);
}
.nav-link.active::before {
  content: '';
  position: absolute;
  left: 0;
  top: 10px;
  bottom: 10px;
  width: 3px;
  border-radius: 0 3px 3px 0;
  background: var(--accent);
  box-shadow: 0 0 10px rgb(0 184 169 / 70%);
}
.nav-current {
  position: absolute;
  right: 12px;
  width: 5px;
  height: 5px;
  background: #7ff0df;
  border-radius: 50%;
}
.sidebar-account {
  position: relative;
  z-index: 1;
  display: flex;
  align-items: center;
  gap: 11px;
  padding: 16px 20px;
  border-top: 1px solid var(--sidebar-line);
  background: rgb(9 14 36 / 26%);
  overflow: hidden;
  white-space: nowrap;
}
.avatar {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  flex: none;
  width: 36px;
  height: 36px;
  border-radius: 11px;
  background: linear-gradient(140deg, #6b5cf5, #00b8a9);
  color: #fff;
  font-family: var(--font-display);
  font-weight: 700;
  font-size: 14px;
  box-shadow: 0 4px 12px -4px rgb(91 76 240 / 70%);
}
.account-copy { min-width: 0; }
.account-copy strong, .account-copy small { display: block; overflow: hidden; text-overflow: ellipsis; }
.account-copy strong { font-size: 13px; color: #f3f5ff; }
.account-copy small { font-size: 11px; color: var(--sidebar-muted); margin-top: 4px; }
.console-main { flex: 1; min-width: 0; display: flex; flex-direction: column; }
.topbar {
  position: relative;
  z-index: 5;
  height: 72px;
  flex: none;
  background: var(--surface-glass);
  backdrop-filter: blur(16px) saturate(1.4);
  -webkit-backdrop-filter: blur(16px) saturate(1.4);
  border-bottom: 1px solid var(--border);
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 0 32px;
}
.topbar::after {
  content: '';
  position: absolute;
  inset: auto 0 -1px;
  height: 2px;
  background: linear-gradient(90deg, transparent, rgb(91 76 240 / 45%) 28%, rgb(0 184 169 / 40%) 72%, transparent);
  opacity: .75;
  pointer-events: none;
}
.topbar-start, .topbar-end { display: flex; align-items: center; gap: 16px; min-width: 0; }
.icon-button {
  width: 38px;
  height: 38px;
  display: grid;
  place-items: center;
  background: none;
  border: 0;
  border-radius: 10px;
  cursor: pointer;
  color: var(--text-secondary);
  transition: background-color .16s ease, color .16s ease;
}
.icon-button:hover { background: var(--primary-soft); color: var(--primary); }
.icon-button svg { width: 19px; height: 19px; }
.menu-mobile { display: none; }
.breadcrumb-parent, .breadcrumb-separator { font-size: 13px; color: var(--text-disabled); }
.breadcrumb-current { font-size: 14px; font-weight: 700; letter-spacing: -.01em; }
.workspace-label {
  display: inline-flex;
  align-items: center;
  gap: 7px;
  font-size: 12px;
  font-weight: 600;
  color: #007f74;
  background: var(--accent-soft);
  padding: 6px 12px;
  border-radius: 999px;
  max-width: 180px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.workspace-label::before {
  content: '';
  flex: none;
  width: 6px;
  height: 6px;
  border-radius: 50%;
  background: var(--accent);
  box-shadow: 0 0 0 3px rgb(0 184 169 / 16%);
}
.user-menu {
  display: flex;
  align-items: center;
  gap: 9px;
  padding: 3px 0 3px 15px;
  background: none;
  border: 0;
  border-left: 1px solid var(--border);
  font: inherit;
  font-size: 13.5px;
  font-weight: 600;
  color: var(--text-primary);
  cursor: pointer;
}
.avatar-small { width: 32px; height: 32px; border-radius: 10px; }
.chevron { color: var(--text-disabled); }
.content-scroll { flex: 1; min-height: 0; overflow: auto; }
.content-inner {
  max-width: 1640px;
  margin: auto;
  padding: 28px clamp(20px, 2.4vw, 36px);
  min-height: calc(100% - 58px);
  /* No fill-mode: a persisted transform/opacity would leave a stacking context
     that keeps dialogs behind the sticky header. */
  animation: content-in .4s ease;
}
@keyframes content-in {
  from { opacity: 0; transform: translateY(7px); }
  to { opacity: 1; transform: translateY(0); }
}
.viewport-layout { overflow: hidden; }
.viewport-layout .content-inner {
  height: 100%;
  min-height: 0;
  padding-block: clamp(12px, 2.5dvh, 24px);
}
.full-bleed .content-inner {
  max-width: none;
  height: 100%;
  min-height: 0;
  padding: 0;
}
.console-footer {
  max-width: 1640px;
  margin: 0 auto;
  display: flex;
  justify-content: space-between;
  padding: 16px clamp(20px, 2.4vw, 36px) 24px;
  color: var(--text-disabled);
  font-size: 11px;
  letter-spacing: .04em;
}
.is-collapsed .sidebar { width: 76px; }
.is-collapsed .sidebar-brand { justify-content: center; padding: 0; }
.is-collapsed .brand-text, .is-collapsed .nav-caption, .is-collapsed .nav-label, .is-collapsed .nav-current, .is-collapsed .account-copy { display: none; }
.is-collapsed .nav-link { justify-content: center; padding: 0; }
.is-collapsed .sidebar-account { justify-content: center; padding: 16px 0; }
.drawer-backdrop { display: none; }
.topbar-start { flex: 1; }
.topbar-end { flex: none; max-width: 55%; }
.user-menu { min-width: 0; max-width: 200px; }
.user-menu > span:not(.avatar) { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.breadcrumb-current { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.nav-caption, .account-copy small { color: var(--sidebar-muted); }
.sidebar :focus-visible { outline-color: #8ef2e2; }
@media (max-width: 767px) {
  .sidebar, .is-collapsed .sidebar {
    position: fixed;
    inset: 0 auto 0 0;
    width: min(288px, 88vw);
    transform: translateX(-100%);
    transition: transform .2s;
    box-shadow: 0 10px 30px #15243a1c;
  }
  .drawer-open .sidebar { transform: translateX(0); }
  .drawer-open.is-collapsed .sidebar-brand { justify-content: flex-start; padding: 0 20px; }
  .drawer-open.is-collapsed .brand-text, .drawer-open.is-collapsed .nav-caption, .drawer-open.is-collapsed .nav-label, .drawer-open.is-collapsed .account-copy { display: block; }
  .drawer-open.is-collapsed .nav-link { justify-content: flex-start; padding: 0 13px; }
  .drawer-open.is-collapsed .sidebar-account { justify-content: flex-start; padding: 16px 20px; }
  .drawer-backdrop {
    display: block;
    position: fixed;
    inset: 0;
    background: #0c122a70;
    backdrop-filter: blur(2px);
    border: 0;
    z-index: 19;
  }
  .menu-mobile { display: grid; }
  .menu-desktop, .workspace-label { display: none; }
  .topbar { height: 62px; padding: 0 16px; }
  .topbar-start { gap: 10px; }
  .topbar-end { gap: 8px; }
  .user-menu > span:not(.avatar) { display: none; }
  .user-menu { padding-left: 10px; }
  .content-inner { padding: 22px 16px; }
  .console-footer { padding: 14px 16px 20px; }
  .breadcrumb-parent, .breadcrumb-separator { display: none; }
}
</style>
