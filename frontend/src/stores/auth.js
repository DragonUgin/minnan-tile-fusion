import { defineStore } from 'pinia'
import { authApi } from '../api/resources.js'

export const useAuthStore = defineStore('auth', {
  state: () => ({
    user: null,
    ready: false,
    loading: false,
    initializationError: null
  }),
  getters: {
    role: state => state.user?.role ?? null,
    isAdmin: state => state.user?.role === 'admin',
    isReviewer: state => state.user?.role === 'reviewer',
    canReview: state => ['admin', 'reviewer'].includes(state.user?.role)
  },
  actions: {
    async initialize() {
      if (this.ready || this.loading) return
      this.loading = true
      try {
        const response = await authApi.me()
        this.user = response.data?.user ?? response.data
      } catch (error) {
        this.user = null
        if (error.status !== 401) this.initializationError = error
      } finally {
        this.ready = true
        this.loading = false
      }
    },
    async login(credentials) {
      const response = await authApi.login(credentials)
      this.user = response.data?.user ?? response.data
      this.ready = true
      this.initializationError = null
      return this.user
    },
    async register(profile) {
      const response = await authApi.register(profile)
      this.user = response.data?.user ?? response.data
      this.ready = true
      this.initializationError = null
      return this.user
    },
    async logout() {
      await authApi.logout()
      this.clear()
    },
    clear() {
      this.user = null
      this.ready = true
    },
    hasRole(roles) {
      return !roles?.length || roles.includes(this.role)
    }
  }
})