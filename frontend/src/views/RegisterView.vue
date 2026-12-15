<script setup>
import { computed, reactive, ref } from 'vue'
import { useRouter } from 'vue-router'
import { useAuthStore } from '../stores/auth.js'
import AppIcon from '../components/AppIcon.vue'

const REMEMBER_KEY = 'minnan.auth.username'
const auth = useAuthStore()
const router = useRouter()

const form = reactive({ username: '', displayName: '', password: '', confirmPassword: '' })
const busy = ref(false)
const errorMessage = ref('')
const showPassword = ref(false)
const showConfirmPassword = ref(false)
const usernameInput = ref(null)

const strength = computed(() => {
  const password = form.password
  if (!password) return 0
  let score = 0
  if (password.length >= 8) score += 1
  if (password.length >= 12) score += 1
  if (/[A-Za-z]/.test(password) && /[0-9]/.test(password)) score += 1
  if (/[^A-Za-z0-9]/.test(password) || password.length >= 16) score += 1
  return Math.min(score, 4)
})

const strengthLabels = ['', '偏弱', '一般', '良好', '很强']
const passwordMismatch = computed(() => form.confirmPassword.length > 0 && form.password !== form.confirmPassword)

function registerErrorMessage(reason) {
  if (!reason) return '注册未完成，请稍后重试。'
  if (reason.code === 'USERNAME_TAKEN' || reason.status === 409) {
    return '这个用户名已经被使用，换一个试试。'
  }
  if (reason.status === 429) return '尝试次数过多，请稍等片刻再试。'
  if (reason.status >= 500) return '服务暂时不可用，请稍后重试。'
  if (!reason.status) return '暂时无法连接服务，请检查网络后重试。'
  if (reason.status === 400 || reason.status === 422) {
    const detail = String(reason.message ?? '')
    if (detail.includes('密码')) return '密码不符合要求：至少 12 位，并同时包含字母和数字。'
    if (detail.includes('用户名')) return '用户名需为 3 至 64 个字符，可使用字母、数字或 ._@-。'
    return '请检查填写内容后重试。'
  }
  return '注册未完成，请稍后重试。'
}

function validate() {
  if (form.username.trim().length < 3) return '用户名至少需要 3 个字符。'
  if (!form.password) return '请设置登录密码。'
  if (form.password.length < 12) return '密码至少需要 12 位字符。'
  if (!/[A-Za-z]/.test(form.password) || !/[0-9]/.test(form.password)) return '密码必须同时包含字母和数字。'
  if (form.password !== form.confirmPassword) return '两次输入的密码不一致，请重新确认。'
  return null
}

function saveRememberedUsername(username) {
  try {
    localStorage.setItem(REMEMBER_KEY, username)
  } catch {
    /* 浏览器禁用存储时忽略，不影响注册 */
  }
}

async function submit() {
  if (busy.value) return
  errorMessage.value = ''
  const problem = validate()
  if (problem) {
    errorMessage.value = problem
    return
  }
  busy.value = true
  try {
    const profile = { username: form.username.trim(), password: form.password }
    const displayName = form.displayName.trim()
    if (displayName) profile.display_name = displayName
    await auth.register(profile)
    saveRememberedUsername(profile.username)
    form.password = ''
    form.confirmPassword = ''
    await router.replace('/dashboard')
  } catch (reason) {
    errorMessage.value = registerErrorMessage(reason)
  } finally {
    busy.value = false
  }
}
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
        <h2>建立你的档案席位，<br />从一块花砖开始。</h2>
        <p>注册后自动登录，默认为普通用户角色，可创建与查看自己的识别任务，并保留完整的判断依据。</p>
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
          <span class="eyebrow">CREATE ACCOUNT</span>
          <h1>创建账号</h1>
          <p>填写基本信息即可开始使用，注册成功后自动进入工作区。</p>
        </header>

        <div v-if="errorMessage" class="auth-alert" role="alert" aria-live="assertive">
          <AppIcon name="warning" :size="17" />
          <p>{{ errorMessage }}</p>
        </div>

        <form class="auth-form" @submit.prevent="submit" novalidate>
          <div class="field">
            <label for="register-username">用户名</label>
            <input
              id="register-username"
              ref="usernameInput"
              v-model="form.username"
              class="input"
              name="username"
              autocomplete="username"
              autocapitalize="none"
              spellcheck="false"
              required
              minlength="3"
              maxlength="64"
              placeholder="3 至 64 个字符"
              @input="errorMessage = ''"
            />
            <p class="field-hint">登录时使用，支持字母、数字与 ._@- 字符。</p>
          </div>

          <div class="field">
            <label for="register-display-name">显示名称<small class="auth-optional">（可选）</small></label>
            <input
              id="register-display-name"
              v-model="form.displayName"
              class="input"
              name="display_name"
              autocomplete="nickname"
              maxlength="128"
              placeholder="留空时默认使用用户名"
              @input="errorMessage = ''"
            />
          </div>

          <div class="field">
            <label for="register-password">密码</label>
            <div class="auth-password">
              <input
                id="register-password"
                v-model="form.password"
                class="input"
                :type="showPassword ? 'text' : 'password'"
                name="password"
                autocomplete="new-password"
                required
                minlength="12"
                maxlength="128"
                placeholder="至少 12 位，包含字母和数字"
                @input="errorMessage = ''"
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
            <div class="auth-strength" :class="`auth-strength-${strength}`" aria-hidden="true">
              <i /><i /><i /><i />
            </div>
            <p class="auth-strength-label">
              <span>至少 12 位，且同时包含字母和数字</span>
              <span v-if="form.password">{{ strengthLabels[strength] }}</span>
            </p>
          </div>

          <div class="field">
            <label for="register-confirm-password">确认密码</label>
            <div class="auth-password">
              <input
                id="register-confirm-password"
                v-model="form.confirmPassword"
                class="input"
                :type="showConfirmPassword ? 'text' : 'password'"
                name="confirm_password"
                autocomplete="new-password"
                required
                maxlength="128"
                placeholder="再次输入同一密码"
                :aria-invalid="passwordMismatch"
                @input="errorMessage = ''"
              />
              <button
                class="auth-reveal"
                type="button"
                :aria-label="showConfirmPassword ? '隐藏确认密码' : '显示确认密码'"
                :title="showConfirmPassword ? '隐藏确认密码' : '显示确认密码'"
                @click="showConfirmPassword = !showConfirmPassword"
              >
                <AppIcon name="eye" :size="17" />
              </button>
            </div>
            <p v-if="passwordMismatch" class="field-hint auth-hint-bad">两次输入的密码不一致。</p>
            <p v-else-if="form.confirmPassword" class="field-hint auth-hint-ok">两次输入的密码一致。</p>
          </div>

          <button class="button button-primary auth-submit" type="submit" :disabled="busy || !form.username.trim() || !form.password || !form.confirmPassword">
            <span v-if="busy" class="spinner" />
            <AppIcon v-else name="users" :size="17" />
            {{ busy ? '正在创建账号…' : '注册并进入工作区' }}
            <AppIcon v-if="!busy" name="arrow" :size="17" />
          </button>
        </form>

        <p class="auth-switch">已有账号？<router-link :to="{ name: 'login' }">返回登录</router-link></p>
        <p class="auth-footnote">会话通过安全 Cookie 保存 · 识别结果需人工复核</p>
      </div>
    </section>
  </main>
</template>

<style src="../styles/auth.css"></style>