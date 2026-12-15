<script setup>
import { computed, onBeforeUnmount, reactive, ref } from 'vue'
import { authApi } from '../api/resources.js'
import { useAuthStore } from '../stores/auth.js'
import { useUiStore } from '../stores/ui.js'
import { roleLabels } from '../utils/format.js'
import AppIcon from '../components/AppIcon.vue'
import ErrorNotice from '../components/ErrorNotice.vue'
import PageHeader from '../components/PageHeader.vue'

const auth = useAuthStore()
const ui = useUiStore()
const form = reactive({ old_password: '', new_password: '', confirm: '' })
const busy = ref(false)
const formError = ref(null)
const validationError = ref('')
const displayName = computed(() => auth.user?.display_name || auth.user?.username || '当前用户')
const username = computed(() => auth.user?.username ?? '—')
const currentRole = computed(() => roleLabels[auth.role] ?? auth.role ?? '—')
const avatarText = computed(() => displayName.value.slice(0, 1))

function clearSecrets() {
  form.old_password = ''
  form.new_password = ''
  form.confirm = ''
}

async function changePassword() {
  if (busy.value) return
  formError.value = null
  validationError.value = ''
  if (form.new_password !== form.confirm) {
    validationError.value = '两次输入的新密码不一致'
    return
  }
  busy.value = true
  try {
    await authApi.changePassword({
      old_password: form.old_password,
      new_password: form.new_password
    })
    clearSecrets()
    ui.notify('密码修改成功，其他会话已撤销', 'success')
  } catch (error) {
    formError.value = error
    ui.notifyError(error)
  } finally {
    busy.value = false
  }
}

onBeforeUnmount(clearSecrets)
</script>

<template>
  <div class="settings-page">
    <PageHeader eyebrow="ACCOUNT SECURITY" title="账号安全" description="查看当前会话账号与角色，并修改自己的登录密码。" />

    <div class="settings-layout">
      <section class="panel account-panel">
        <div class="panel-header">
          <div>
            <h2 class="panel-title"><AppIcon name="user" :size="18" />当前账号</h2>
            <p>信息来自当前认证会话</p>
          </div>
        </div>
        <div class="panel-body stack">
          <div class="current-user">
            <span class="avatar current-avatar">{{ avatarText }}</span>
            <div>
              <strong>{{ displayName }}</strong>
              <span>{{ currentRole }}</span>
            </div>
          </div>
          <dl class="definition-list account-details">
            <div>
              <dt>用户名</dt>
              <dd>{{ username }}</dd>
            </div>
            <div>
              <dt>角色</dt>
              <dd><span class="tag">{{ currentRole }}</span></dd>
            </div>
          </dl>
          <div class="notice">
            <AppIcon name="info" :size="17" />
            <p>这里仅展示当前会话提供的用户与角色信息。退出登录可使用页面右上角按钮。</p>
          </div>
        </div>
      </section>

      <section class="panel password-panel">
        <div class="panel-header">
          <div>
            <h2 class="panel-title"><AppIcon name="lock" :size="18" />修改密码</h2>
            <p>管理员、复核员和普通用户均可修改自己的密码</p>
          </div>
        </div>
        <div class="panel-body">
          <form class="stack" :aria-busy="busy" @submit.prevent="changePassword">
            <ErrorNotice :error="formError" title="密码未修改" compact />
            <p v-if="validationError" class="validation-error" role="alert">{{ validationError }}</p>
            <div class="field">
              <label for="settings-old-password">当前密码</label>
              <input id="settings-old-password" v-model="form.old_password" class="input" type="password" name="old_password" autocomplete="current-password" required :disabled="busy" />
            </div>
            <div class="field">
              <label for="settings-new-password">新密码</label>
              <input id="settings-new-password" v-model="form.new_password" class="input" type="password" name="new_password" autocomplete="new-password" required :disabled="busy" />
            </div>
            <div class="field">
              <label for="settings-confirm-password">确认新密码</label>
              <input id="settings-confirm-password" v-model="form.confirm" class="input" type="password" name="confirm" autocomplete="new-password" required :disabled="busy" />
              <p class="field-hint">确认字段仅用于本地一致性校验，不会发送至服务端。</p>
            </div>
            <div class="password-submit">
              <p>修改成功后，当前会话继续有效，其他会话将由服务端撤销。</p>
              <button class="button button-primary" type="submit" :disabled="busy">
                <span v-if="busy" class="spinner" aria-hidden="true" />
                <AppIcon v-else name="save" :size="16" />
                {{ busy ? '正在修改' : '修改密码' }}
              </button>
            </div>
          </form>
        </div>
      </section>
    </div>
  </div>
</template>

<style scoped>
.settings-layout {
  display: grid;
  grid-template-columns: minmax(260px, 0.8fr) minmax(360px, 1.2fr);
  align-items: start;
  gap: 18px;
}

.current-user {
  display: flex;
  align-items: center;
  gap: 14px;
  padding-bottom: 19px;
  border-bottom: 1px solid var(--line-soft);
}

.current-avatar {
  width: 48px;
  height: 48px;
  border-radius: 12px;
  font-size: 18px;
}

.current-user > div {
  display: flex;
  min-width: 0;
  flex-direction: column;
  gap: 5px;
}

.current-user strong {
  overflow: hidden;
  font-size: 16px;
  font-weight: 600;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.current-user span:not(.avatar) {
  color: var(--muted);
  font-size: 11px;
}

.account-details {
  grid-template-columns: 1fr;
}

.password-submit {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 18px;
  padding-top: 18px;
  border-top: 1px solid var(--line-soft);
}

.password-submit p {
  max-width: 330px;
  margin: 0;
  color: var(--muted);
  font-size: 11px;
  line-height: 1.65;
}

.password-submit .button {
  flex: 0 0 auto;
}

.validation-error {
  margin: 0;
  padding: 11px 13px;
  color: var(--red);
  border: 1px solid rgba(239, 139, 145, 0.25);
  border-radius: 8px;
  background: rgba(239, 139, 145, 0.07);
  font-size: 12px;
}

@media (max-width: 900px) {
  .settings-layout {
    grid-template-columns: 1fr;
  }
}

@media (max-width: 520px) {
  .password-submit {
    align-items: stretch;
    flex-direction: column;
  }

  .password-submit .button {
    width: 100%;
  }
}
</style>