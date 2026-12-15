<script setup>
import { onMounted, reactive, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { useAuthStore } from '../stores/auth.js'
import AppIcon from '../components/AppIcon.vue'

const REMEMBER_KEY = 'minnan.auth.username'
const auth = useAuthStore()
const route = useRoute()
const router = useRouter()

const form = reactive({ username: '', password: '' })
const busy = ref(false)
const errorMessage = ref('')
const showPassword = ref(false)
const capsLock = ref(false)
const remember = ref(true)
const usernameInput = ref(null)
const passwordInput = ref(null)

function readRememberedUsername() {
  try {
    return localStorage.getItem(REMEMBER_KEY) ?? ''
  } catch {
    return ''
  }
}

function saveRememberedUsername(username) {
  try {
    if (username) localStorage.setItem(REMEMBER_KEY, username)
    else localStorage.removeItem(REMEMBER_KEY)
  } catch {
    /* 浏览器禁用存储时忽略，不影响登录 */
  }
}

function loginErrorMessage(reason) {
  if (!reason) return '登录未完成，请稍后重试。'
  if (reason.code === 'AUTH_INVALID_CREDENTIALS' || reason.status === 401) {
    return '账号或密码不正确，请重新输入。'
  }
  if (reason.status === 429) return '尝试次数过多，请稍等片刻再试。'
  if (reason.status === 403) return '该账号暂时无法登录，请联系管理员。'
  if (reason.status >= 500) return '服务暂时不可用，请稍后重试。'
  if (!reason.status) return '暂时无法连接服务，请检查网络后重试。'
  return '登录未完成，请稍后重试。'
}

function handlePasswordKey(event) {
  if (typeof event.getModifierState === 'function') {
    capsLock.value = event.getModifierState('CapsLock')
  }
}

function clearError() {
  errorMessage.value = ''
}

async function submit() {
  if (busy.value) return
  clearError()
  const username = form.username.trim()
  if (!username || !form.password) {
    errorMessage.value = '请输入账号和密码。'
    return
  }
  busy.value = true
  try {
    await auth.login({ username, password: form.password })
    saveRememberedUsername(remember.value ? username : '')
    form.password = ''
    const redirect = typeof route.query.redirect === 'string' && route.query.redirect.startsWith('/') && !route.query.redirect.startsWith('//')
      ? route.query.redirect
      : '/dashboard'
    await router.replace(redirect)
  } catch (reason) {
    errorMessage.value = loginErrorMessage(reason)
    form.password = ''
    passwordInput.value?.focus()
  } finally {
    busy.value = false
  }
}

onMounted(() => {
  const saved = readRememberedUsername()
  if (saved) {
    form.username = saved
    remember.value = true
    passwordInput.value?.focus()
  } else {
    usernameInput.value?.focus()
  }
})
</script>

<template>
  <main class="auth-page">
    <section class="auth-visual" aria-label="闽南花砖档案介绍">
      <div class="auth-brand">
        <span class="brand-mark" aria-hidden="true"><i /><i /><i /><i /></span>
        <span><strong>闽南花砖档案</strong><small>MINNAN TILE ARCHIVE</small></span>
      </div>
      <div class="auth-tiles" aria-hidden="true">
        <div v-for="index in 9" :key="index" class="auth-tile"><span /><i /><b /></div>
        <div class="auth-crosshair"><span /><span /></div>
      </div>
      <div class="auth-statement">
        <span class="eyebrow">HERITAGE · EVIDENCE · TRACEABILITY</span>
        <h2>让每一块花砖，<br />都有可追溯的答案。</h2>
        <p>以可解释的候选建议连接图像、版本与人工复核，保留每一次判断的依据。</p>
        <div class="auth-features">
          <span><AppIcon name="patterns" :size="16" />非破坏式版本</span>
          <span><AppIcon name="review" :size="16" />人工最终确认</span>
          <span><AppIcon name="audit" :size="16" />全链路追溯</span>
        </div>
      </div>
      <span class="auth-index mono">ARCHIVE NO. 001 / MINNAN</span>
    </section>

    <section class="auth-form-area">
      <div class="auth-mobile-brand">闽南花砖档案 <small>MINNAN TILE ARCHIVE</small></div>
      <div class="auth-card">
        <header class="auth-card-head">
          <span class="eyebrow">ARCHIVE ACCESS</span>
          <h1>登录工作区</h1>
          <p>使用你的账号和密码进入闽南花砖档案。</p>
        </header>

        <div v-if="errorMessage" class="auth-alert" role="alert" aria-live="assertive">
          <AppIcon name="warning" :size="17" />
          <p>{{ errorMessage }}</p>
        </div>

        <form class="auth-form" @submit.prevent="submit" novalidate>
          <div class="field">
            <label for="username">账号</label>
            <input
              id="username"
              ref="usernameInput"
              v-model="form.username"
              class="input"
              name="username"
              autocomplete="username"
              autocapitalize="none"
              spellcheck="false"
              maxlength="64"
              required
              placeholder="请输入账号"
              @input="clearError"
            />
          </div>

          <div class="field">
            <label for="password">密码</label>
            <div class="auth-password">
              <input
                id="password"
                ref="passwordInput"
                v-model="form.password"
                class="input"
                :type="showPassword ? 'text' : 'password'"
                name="password"
                autocomplete="current-password"
                maxlength="128"
                required
                placeholder="请输入密码"
                @input="clearError"
                @keydown="handlePasswordKey"
                @keyup="handlePasswordKey"
              />
              <button
                class="auth-reveal"
                type="button"
                :aria-label="showPassword ? '隐藏密码' : '显示密码'"
                :title="showPassword ? '隐藏密码' : '显示密码'"
                @click="showPassword = !showPassword"
              >
                <AppIcon name="eye" :size="17" />
              </button>
            </div>
            <p v-if="capsLock" class="auth-caps">大写锁定已开启</p>
          </div>

          <div class="auth-row">
            <label class="auth-check">
              <input v-model="remember" type="checkbox" />
              记住账号
            </label>
          </div>

          <button class="button button-primary auth-submit" type="submit" :disabled="busy || !form.username.trim() || !form.password">
            <span v-if="busy" class="spinner" />
            <AppIcon v-else name="lock" :size="17" />
            {{ busy ? '正在登录…' : '进入工作区' }}
            <AppIcon v-if="!busy" name="arrow" :size="17" />
          </button>
        </form>

        <p class="auth-switch">还没有账号？<router-link :to="{ name: 'register' }">立即注册</router-link></p>
        <p class="auth-footnote">会话通过安全 Cookie 保存 · 识别结果需人工复核</p>
      </div>
    </section>
  </main>
</template>

<style src="../styles/auth.css"></style>