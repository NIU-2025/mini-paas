<script setup>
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
          <span class="workspace-label" :title="user.hasRole('admin') ? '管理员' : (user.namespaceName || '工作空间')">{{ user.hasRole('admin') ? '管理员' : (user.namespaceName || '工作空间') }}</span>
          <el-dropdown trigger="click">
            <button class="user-menu" aria-label="用户菜单">
              <span class="avatar avatar-small">{{ (user.user?.username || 'U').slice(0, 1).toUpperCase() }}</span>
              <span :title="user.user?.username">{{ user.user?.username }}</span>
              <span class="chevron">⌄</span>
            </button>
            <template #dropdown>
              <el-dropdown-menu>
                <el-dropdown-item disabled>{{ user.user?.email }}</el-dropdown-item>
                <el-dropdown-item divided @click="logout">退出登录</el-dropdown-item>
              </el-dropdown-menu>
            </template>
          </el-dropdown>
        </div>
      </header>
      <div class="content-scroll" :class="{ 'viewport-layout': route.meta.viewportLayout }">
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
  background: var(--app-bg);
}
.sidebar {
  width: 240px;
  flex: none;
  display: flex;
  flex-direction: column;
  background: var(--sidebar-bg);
  color: var(--sidebar-text);
  border-right: 1px solid #243955;
  transition: width .2s;
  z-index: 20;
}
.sidebar-brand {
  height: 64px;
  display: flex;
  align-items: center;
  gap: 11px;
  padding: 0 22px;
  text-decoration: none;
  color: #f5f8ff;
  font-size: 17px;
  font-weight: 700;
  letter-spacing: -.03em;
  border-bottom: 1px solid #2a3b54;
  white-space: nowrap;
}
.brand-text small {
  display: block;
  color: #98a6b9;
  font-size: 10px;
  font-weight: 500;
  letter-spacing: .04em;
  margin-top: 3px;
}
.sidebar-scroll {
  flex: 1;
  overflow-y: auto;
  overflow-x: hidden;
  padding: 24px 12px;
}
.nav-group+.nav-group {
  margin-top: 29px;
}
.nav-caption {
  font-size: 11px;
  color: #9aa7b8;
  letter-spacing: .06em;
  padding: 0 12px;
  margin-bottom: 10px;
  white-space: nowrap;
}
.nav-link {
  position: relative;
  display: flex;
  align-items: center;
  gap: 12px;
  min-height: 43px;
  margin: 3px 0;
  padding: 0 12px;
  border-radius: 8px;
  color: var(--sidebar-text);
  text-decoration: none;
  font-size: 14px;
  font-weight: 500;
  white-space: nowrap;
}
.nav-link .nav-icon { width: 19px; height: 19px; flex-shrink: 0; }
.nav-link:hover {
  background: var(--sidebar-hover);
  color: #fff;
}
.nav-link.active {
  background: var(--sidebar-active);
  color: #fff;
  font-weight: 600;
}
.nav-current {
  position: absolute;
  right: 12px;
  width: 5px;
  height: 5px;
  background: #a9d3ff;
  border-radius: 50%;
}
.sidebar-account {
  display: flex;
  align-items: center;
  gap: 11px;
  padding: 18px 21px;
  border-top: 1px solid #2a3b54;
  overflow: hidden;
  white-space: nowrap;
}
.avatar {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  flex: none;
  width: 34px;
  height: 34px;
  border-radius: 10px;
  background: #eaf0fd;
  color: #3b68ba;
  font-weight: 700;
  font-size: 13px;
}
.account-copy {
  min-width: 0;
}
.account-copy strong,.account-copy small {
  display: block;
  overflow: hidden;
  text-overflow: ellipsis;
}
.account-copy strong {
  font-size: 13px;
}
.account-copy small {
  font-size: 11px;
  color: #98a5b7;
  margin-top: 4px;
}
.console-main {
  flex: 1;
  min-width: 0;
  display: flex;
  flex-direction: column;
}
.topbar {
  height: 64px;
  flex: none;
  background: var(--surface);
  border-bottom: 1px solid var(--border);
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 0 32px;
}
.topbar-start,.topbar-end {
  display: flex;
  align-items: center;
  gap: 16px;
  min-width: 0;
}
.icon-button {
  width: 34px;
  height: 34px;
  display: grid;
  place-items: center;
  background: none;
  border: 0;
  border-radius: 7px;
  cursor: pointer;
  color: #708098;
}
.icon-button:hover {
  background: #f4f7fb;
}
.icon-button svg {
  width: 19px;
  height: 19px;
}
.menu-mobile {
  display: none;
}
.breadcrumb-parent,.breadcrumb-separator {
  font-size: 13px;
  color: #9aa7b8;
}
.breadcrumb-current {
  font-size: 13px;
  font-weight: 600;
}
.workspace-label {
  font-size: 12px;
  color: #8492a7;
  max-width: 170px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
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
  font-size: 13px;
  color: var(--text-primary);
  cursor: pointer;
}
.avatar-small {
  width: 30px;
  height: 30px;
  border-radius: 9px;
}
.chevron {
  color: #a0acba;
}
.content-scroll {
  flex: 1;
  min-height: 0;
  overflow: auto;
}
.content-inner {
  max-width: 1600px;
  margin: auto;
  padding: 24px clamp(20px,2.4vw,36px);
  min-height: calc(100% - 58px);
}
.viewport-layout {
  overflow: hidden;
}
.viewport-layout .content-inner {
  height: 100%;
  min-height: 0;
  padding-block: clamp(12px, 2.5dvh, 24px);
}
.console-footer {
  max-width: 1600px;
  margin: 0 auto;
  display: flex;
  justify-content: space-between;
  padding: 16px clamp(20px,2.4vw,36px) 24px;
  color: #a0acba;
  font-size: 11px;
  letter-spacing: .02em;
}
.is-collapsed .sidebar {
  width: 72px;
}
.is-collapsed .sidebar-brand {
  padding: 0 18px;
}
.is-collapsed .brand-text,.is-collapsed .nav-caption,.is-collapsed .nav-label,.is-collapsed .nav-current,.is-collapsed .account-copy {
  display: none;
}
.is-collapsed .nav-link {
  justify-content: center;
  padding: 0;
}
.is-collapsed .sidebar-account {
  padding: 18px;
}
.drawer-backdrop {
  display: none;
}
.topbar-start {
  flex: 1;
}
.topbar-end {
  flex: none;
  max-width: 55%;
}
.user-menu {
  min-width: 0;
  max-width: 200px;
}
.user-menu>span:not(.avatar) {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.breadcrumb-current {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.workspace-label { padding: 5px 10px; border-radius: 6px; background: var(--surface-muted); }
.workspace-label,.breadcrumb-parent,.breadcrumb-separator {
  color: var(--text-secondary);
}
.nav-caption,.account-copy small { color: var(--sidebar-muted); }
.sidebar :focus-visible { outline-color: #a9d3ff; }
@media(max-width:767px) {
  .sidebar,.is-collapsed .sidebar {
    position: fixed;
    inset: 0 auto 0 0;
    width: min(280px, 88vw);
    transform: translateX(-100%);
    transition: transform .2s;
    box-shadow: 0 10px 30px #15243a1c;
  }
  .drawer-open .sidebar {
    transform: translateX(0);
  }
  .drawer-open.is-collapsed .sidebar-brand {
    padding: 0 22px;
  }
  .drawer-open.is-collapsed .brand-text,.drawer-open.is-collapsed .nav-caption,.drawer-open.is-collapsed .nav-label,.drawer-open.is-collapsed .account-copy {
    display: block;
  }
  .drawer-open.is-collapsed .nav-link {
    justify-content: flex-start;
    padding: 0 12px;
  }
  .drawer-open.is-collapsed .sidebar-account {
    padding: 18px 21px;
  }
  .drawer-backdrop {
    display: block;
    position: fixed;
    inset: 0;
    background: #17203366;
    border: 0;
    z-index: 19;
  }
  .menu-mobile {
    display: grid;
  }
  .menu-desktop,.workspace-label {
    display: none;
  }
  .topbar {
    height: 60px;
    padding: 0 16px;
  }
  .topbar-start {
    gap: 10px;
  }
  .topbar-end {
    gap: 8px;
  }
  .user-menu>span:not(.avatar) {
    display: none;
  }
  .user-menu {
    padding-left: 10px;
  }
  .content-inner {
    padding: 24px 16px;
  }
  .console-footer {
    padding: 14px 16px 20px;
  }
  .breadcrumb-parent {
    display: none;
  }
  .breadcrumb-separator {
    display: none;
  }
}
</style>
