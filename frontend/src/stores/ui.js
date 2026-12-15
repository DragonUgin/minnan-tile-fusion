import { defineStore } from 'pinia'

let sequence = 0

export const useUiStore = defineStore('ui', {
  state: () => ({
    toasts: [],
    sidebarOpen: false
  }),
  actions: {
    notify(message, tone = 'info', detail = '') {
      const id = ++sequence
      this.toasts.push({ id, message, tone, detail })
      window.setTimeout(() => this.dismiss(id), tone === 'danger' ? 9000 : 4500)
      return id
    },
    notifyError(error) {
      return this.notify(error.message ?? '操作未完成', 'danger', [error.code, error.requestId && `request_id: ${error.requestId}`].filter(Boolean).join(' · '))
    },
    dismiss(id) {
      this.toasts = this.toasts.filter(item => item.id !== id)
    }
  }
})