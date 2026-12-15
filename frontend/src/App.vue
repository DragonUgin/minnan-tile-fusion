<script setup>
import { onBeforeUnmount, onMounted } from 'vue'
import { useRouter } from 'vue-router'
import { useAuthStore } from './stores/auth.js'
import { useUiStore } from './stores/ui.js'
import AppIcon from './components/AppIcon.vue'

const router = useRouter()
const auth = useAuthStore()
const ui = useUiStore()

const PUBLIC_ROUTE_NAMES = new Set(['login', 'register'])

function handleExpired(event) {
  const current = router.currentRoute.value
  auth.clear()
  if (PUBLIC_ROUTE_NAMES.has(current.name)) return
  ui.notify('会话已失效，请重新登录', 'danger', event.detail?.requestId ? `request_id: ${event.detail.requestId}` : '')
  router.push({ name: 'login', query: { redirect: current.fullPath } })
}

onMounted(() => window.addEventListener('session-expired', handleExpired))
onBeforeUnmount(() => window.removeEventListener('session-expired', handleExpired))
</script>

<template>
  <RouterView />
  <div class="toast-region" aria-live="polite" aria-atomic="false">
    <div v-for="toast in ui.toasts" :key="toast.id" class="toast" :class="`toast-${toast.tone}`">
      <AppIcon :name="toast.tone === 'danger' ? 'warning' : toast.tone === 'success' ? 'check' : 'info'" :size="19" />
      <div class="toast-copy">
        <strong>{{ toast.message }}</strong>
        <span v-if="toast.detail" class="mono">{{ toast.detail }}</span>
      </div>
      <button class="icon-button" type="button" aria-label="关闭通知" @click="ui.dismiss(toast.id)">
        <AppIcon name="close" :size="17" />
      </button>
    </div>
  </div>
</template>