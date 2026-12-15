<script setup>
import { computed, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { useAuthStore } from '../stores/auth.js'
import { useUiStore } from '../stores/ui.js'
import { roleLabels } from '../utils/format.js'
import AppIcon from './AppIcon.vue'

const auth = useAuthStore()
const ui = useUiStore()
const route = useRoute()
const router = useRouter()
const loggingOut = ref(false)

const groups = computed(() => [
  {
    label: '工作区',
    items: [
      { name: 'dashboard', label: '总览', icon: 'grid', roles: ['admin', 'reviewer', 'user'] },
      { name: 'tasks', label: '任务档案', icon: 'tasks', roles: ['admin', 'reviewer', 'user'] },
      { name: 'pattern-search', label: '属性检索', icon: 'search', roles: ['admin', 'reviewer', 'user'] },
      { name: 'review-queue', label: '复核队列', icon: 'review', roles: ['admin', 'reviewer'] }
    ]
  },
  {
    label: '数据与模型',
    items: [
      { name: 'intake-drafts', label: '待入库草稿', icon: 'import', roles: ['admin', 'reviewer'] },
      { name: 'patterns', label: '图案与别名', icon: 'patterns', roles: ['admin', 'reviewer'] },
      { name: 'samples', label: '样本治理', icon: 'samples', roles: ['admin'] },
      { name: 'imports', label: '样本导入', icon: 'import', roles: ['admin'] },
      { name: 'models', label: '模型版本', icon: 'models', roles: ['admin'] },
      { name: 'configs', label: '配置版本', icon: 'configs', roles: ['admin'] }
    ]
  },
  {
    label: '系统',
    items: [
      { name: 'users', label: '用户与角色', icon: 'users', roles: ['admin'] },
      { name: 'audit', label: '审计查询', icon: 'audit', roles: ['admin'] },
      { name: 'monitoring', label: '运行监控', icon: 'monitoring', roles: ['admin'] },
      { name: 'exports', label: '导出中心', icon: 'exports', roles: ['admin', 'reviewer', 'user'] }
    ]
  }
].map(group => ({ ...group, items: group.items.filter(item => item.roles.includes(auth.role)) })).filter(group => group.items.length))

async function logout() {
  loggingOut.value = true
  try {
    await auth.logout()
    router.push({ name: 'login' })
  } catch (error) {
    ui.notifyError(error)
  } finally {
    loggingOut.value = false
  }
}

watch(() => route.fullPath, () => { ui.sidebarOpen = false })
</script>

<template>
  <div class="shell">
    <button v-if="ui.sidebarOpen" class="sidebar-scrim" aria-label="关闭导航" @click="ui.sidebarOpen = false" />
    <aside class="sidebar" :class="{ 'sidebar-open': ui.sidebarOpen }">
      <RouterLink class="brand" :to="{ name: 'dashboard' }" aria-label="闽南花砖档案首页">
        <span class="brand-mark" aria-hidden="true"><i /><i /><i /><i /></span>
        <span><strong>闽南花砖档案</strong><small>MINNAN TILE ARCHIVE</small></span>
      </RouterLink>
      <nav class="sidebar-nav" aria-label="主导航">
        <div v-for="group in groups" :key="group.label" class="nav-group">
          <span class="nav-label">{{ group.label }}</span>
          <RouterLink v-for="item in group.items" :key="item.name" :to="{ name: item.name }" class="nav-item" active-class="nav-item-active">
            <AppIcon :name="item.icon" :size="18" />
            <span>{{ item.label }}</span>
            <span class="nav-indicator" />
          </RouterLink>
        </div>
      </nav>
      <div class="sidebar-foot">
        <span class="live-dot" />
        <span>本地档案工作区</span>
        <span class="mono">API v1</span>
      </div>
    </aside>
    <div class="shell-main">
      <header class="topbar">
        <div class="topbar-left">
          <button class="icon-button mobile-menu" type="button" aria-label="打开导航" @click="ui.sidebarOpen = true">
            <AppIcon name="menu" />
          </button>
          <div>
            <span class="topbar-kicker">ARCHIVE / {{ String(route.name ?? '').toUpperCase() }}</span>
            <strong>{{ route.meta.title }}</strong>
          </div>
        </div>
        <div class="topbar-right">
          <RouterLink class="user-chip" :to="{ name: 'settings' }">
            <span class="avatar">{{ (auth.user?.display_name ?? auth.user?.username ?? '档').slice(0, 1) }}</span>
            <span class="user-chip-copy"><strong>{{ auth.user?.display_name ?? auth.user?.username }}</strong><small>{{ roleLabels[auth.role] }}</small></span>
            <AppIcon name="settings" :size="17" />
          </RouterLink>
          <button class="icon-button" type="button" title="退出登录" aria-label="退出登录" :disabled="loggingOut" @click="logout">
            <AppIcon name="logout" />
          </button>
        </div>
      </header>
      <div class="demo-banner demo-banner-neutral" role="note">
        <AppIcon name="info" :size="16" />
        <strong>REFERENCE LIBRARY / 参考图库</strong>
        <span>候选来自参考图库，Top-K 仅为建议，最终须人工确认。</span>
      </div>
      <main class="workspace" tabindex="-1">
        <RouterView />
      </main>
    </div>
  </div>
</template>