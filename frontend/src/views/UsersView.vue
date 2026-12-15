<script setup>
import { onBeforeUnmount, onMounted, reactive, ref } from 'vue'
import { usersApi } from '../api/resources.js'
import { DEFAULT_PAGE_SIZE } from '../constants.js'
import { useUiStore } from '../stores/ui.js'
import { formatDate, listOf, roleLabels } from '../utils/format.js'
import AppIcon from '../components/AppIcon.vue'
import BaseModal from '../components/BaseModal.vue'
import EmptyState from '../components/EmptyState.vue'
import ErrorNotice from '../components/ErrorNotice.vue'
import LoadingState from '../components/LoadingState.vue'
import PageHeader from '../components/PageHeader.vue'
import PaginationBar from '../components/PaginationBar.vue'
import StatusBadge from '../components/StatusBadge.vue'

const ui = useUiStore()
const users = ref([])
const pagination = reactive({ page: 1, pageSize: DEFAULT_PAGE_SIZE, total: 0 })
const roleFilter = ref('')
const listBusy = ref(false)
const listError = ref(null)
const modal = ref('')
const target = ref(null)
const detail = ref(null)
const detailBusy = ref(false)
const detailError = ref(null)
const actionBusy = ref(false)
const actionError = ref(null)
const validationError = ref('')
const confirmKind = ref('')
const createForm = reactive({ username: '', display_name: '', role: 'user', password: '', confirm: '' })
const editForm = reactive({ display_name: '', role: 'user', status: 'active' })
const resetForm = reactive({ password: '', confirm: '' })
const userStatusLabels = { active: '正常', disabled: '已停用' }
let listVersion = 0
let detailVersion = 0

function userId(user) {
  return user?.id ?? user?.user_id ?? ''
}

function userLabel(user) {
  return user?.display_name || user?.username || '该用户'
}

function clearActionState() {
  actionError.value = null
  validationError.value = ''
}

function resetCreateForm() {
  Object.assign(createForm, { username: '', display_name: '', role: 'user', password: '', confirm: '' })
}

function resetPasswordForm() {
  resetForm.password = ''
  resetForm.confirm = ''
}

function finishModal() {
  if (modal.value === 'create') resetCreateForm()
  if (modal.value === 'reset') resetPasswordForm()
  modal.value = ''
  target.value = null
  detail.value = null
  detailError.value = null
  confirmKind.value = ''
  detailVersion += 1
  clearActionState()
}

function dismissModal() {
  if (actionBusy.value || detailBusy.value) return
  finishModal()
}

async function loadUsers(notify = false) {
  const version = ++listVersion
  listBusy.value = true
  listError.value = null
  try {
    const response = await usersApi.list({
      page: pagination.page,
      page_size: pagination.pageSize,
      role: roleFilter.value || undefined
    })
    if (version !== listVersion) return
    const result = listOf(response.data)
    users.value = result.items
    pagination.page = result.page
    pagination.pageSize = result.pageSize
    pagination.total = result.total
    if (notify) ui.notify('用户列表已刷新', 'success')
  } catch (error) {
    if (version !== listVersion) return
    users.value = []
    pagination.total = 0
    listError.value = error
  } finally {
    if (version === listVersion) listBusy.value = false
  }
}

function applyRoleFilter() {
  pagination.page = 1
  loadUsers()
}

function clearRoleFilter() {
  roleFilter.value = ''
  pagination.page = 1
  loadUsers()
}

function changePage(page) {
  if (listBusy.value || page < 1 || page === pagination.page) return
  pagination.page = page
  loadUsers()
}

function openCreate() {
  resetCreateForm()
  clearActionState()
  target.value = null
  detail.value = null
  modal.value = 'create'
}

async function createUser() {
  clearActionState()
  if (createForm.password !== createForm.confirm) {
    validationError.value = '两次输入的初始密码不一致'
    return
  }
  actionBusy.value = true
  try {
    const username = createForm.username.trim()
    await usersApi.create({
      username,
      display_name: createForm.display_name.trim(),
      role: createForm.role,
      password: createForm.password
    })
    finishModal()
    ui.notify(`用户 ${username} 已创建`, 'success')
    await loadUsers()
  } catch (error) {
    actionError.value = error
    ui.notifyError(error)
  } finally {
    actionBusy.value = false
  }
}

function openDetail(user) {
  target.value = user
  detail.value = null
  detailError.value = null
  clearActionState()
  modal.value = 'detail'
  loadDetail()
}

async function loadDetail() {
  const id = userId(target.value)
  if (!id) return
  const version = ++detailVersion
  detailBusy.value = true
  detailError.value = null
  try {
    const response = await usersApi.get(id)
    if (version !== detailVersion) return
    detail.value = response.data?.user ?? response.data
  } catch (error) {
    if (version === detailVersion) detailError.value = error
  } finally {
    if (version === detailVersion) detailBusy.value = false
  }
}

function openEdit() {
  const source = detail.value ?? target.value
  Object.assign(editForm, {
    display_name: source?.display_name ?? '',
    role: source?.role ?? 'user',
    status: source?.status ?? 'active'
  })
  clearActionState()
  modal.value = 'edit'
}

async function saveEdit() {
  const id = userId(target.value)
  if (!id || actionBusy.value) return
  clearActionState()
  actionBusy.value = true
  try {
    await usersApi.update(id, {
      display_name: editForm.display_name.trim(),
      role: editForm.role,
      status: editForm.status
    })
    finishModal()
    ui.notify('用户显示名、角色与状态已更新', 'success')
    await loadUsers()
  } catch (error) {
    actionError.value = error
    ui.notifyError(error)
  } finally {
    actionBusy.value = false
  }
}

function openReset() {
  resetPasswordForm()
  clearActionState()
  modal.value = 'reset'
}

async function resetPassword() {
  const id = userId(target.value)
  if (!id || actionBusy.value) return
  clearActionState()
  if (resetForm.password !== resetForm.confirm) {
    validationError.value = '两次输入的临时密码不一致'
    return
  }
  actionBusy.value = true
  try {
    await usersApi.resetPassword(id, { password: resetForm.password })
    resetPasswordForm()
    finishModal()
    ui.notify('临时密码已重置，该用户的会话已撤销', 'success')
    await loadUsers()
  } catch (error) {
    actionError.value = error
    ui.notifyError(error)
  } finally {
    actionBusy.value = false
  }
}

function openConfirm(kind) {
  confirmKind.value = kind
  clearActionState()
  modal.value = 'confirm'
}

async function runConfirmedAction() {
  const id = userId(target.value)
  const kind = confirmKind.value
  if (!id || actionBusy.value) return
  clearActionState()
  actionBusy.value = true
  try {
    if (kind === 'disable') {
      await usersApi.update(id, { status: 'disabled' })
      ui.notify('账号已停用', 'success')
    } else {
      await usersApi.revoke(id)
      ui.notify('该用户的会话已撤销', 'success')
    }
    finishModal()
    if (kind === 'disable') await loadUsers()
  } catch (error) {
    actionError.value = error
    ui.notifyError(error)
  } finally {
    actionBusy.value = false
  }
}

function booleanLabel(value) {
  if (value === true) return '是'
  if (value === false) return '否'
  return '—'
}

onMounted(() => loadUsers())
onBeforeUnmount(() => {
  listVersion += 1
  detailVersion += 1
  resetCreateForm()
  resetPasswordForm()
})
</script>

<template>
  <div class="users-page">
    <PageHeader eyebrow="ACCESS CONTROL" title="用户与角色" description="通过真实用户 API 管理账号、角色、状态和登录会话。">
      <template #actions>
        <button class="button button-secondary" type="button" :disabled="listBusy" @click="loadUsers(true)">
          <AppIcon name="refresh" :size="17" />
          {{ listBusy ? '正在刷新' : '刷新' }}
        </button>
        <button class="button button-primary" type="button" :disabled="actionBusy" @click="openCreate">
          <AppIcon name="plus" :size="17" />
          创建用户
        </button>
      </template>
    </PageHeader>

    <form class="filter-bar" @submit.prevent="applyRoleFilter">
      <div class="field">
        <label for="user-role-filter">角色筛选</label>
        <select id="user-role-filter" v-model="roleFilter" class="select" :disabled="listBusy" @change="applyRoleFilter">
          <option value="">全部角色</option>
          <option value="admin">管理员</option>
          <option value="reviewer">复核员</option>
          <option value="user">普通用户</option>
        </select>
      </div>
      <button v-if="roleFilter" class="button button-ghost" type="button" :disabled="listBusy" @click="clearRoleFilter">清除筛选</button>
    </form>

    <section class="panel users-panel" :aria-busy="listBusy">
      <div class="panel-header">
        <div>
          <h2 class="panel-title"><AppIcon name="users" :size="18" />用户目录</h2>
          <p>共 {{ pagination.total }} 个账号，每页 {{ pagination.pageSize }} 条</p>
        </div>
      </div>
      <LoadingState v-if="listBusy" label="正在读取用户列表" />
      <ErrorNotice v-else-if="listError" class="panel-error" :error="listError" title="用户列表未能载入" @retry="loadUsers()" />
      <EmptyState v-else-if="!users.length" icon="users" title="没有匹配的用户" description="当前角色筛选条件下没有账号记录。">
        <button v-if="roleFilter" class="button button-secondary" type="button" @click="clearRoleFilter">查看全部角色</button>
      </EmptyState>
      <div v-else class="table-wrap">
        <table class="data-table users-table">
          <thead>
            <tr>
              <th>用户</th>
              <th>角色</th>
              <th>状态</th>
              <th>最近登录</th>
              <th>创建时间</th>
              <th><span class="sr-only">操作</span></th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="user in users" :key="userId(user)">
              <td>
                <div class="user-identity">
                  <strong>{{ user.display_name || user.username }}</strong>
                  <span class="mono">@{{ user.username }}</span>
                </div>
              </td>
              <td><span class="tag">{{ roleLabels[user.role] ?? user.role ?? '—' }}</span></td>
              <td><StatusBadge :status="user.status" :label="userStatusLabels[user.status] ?? user.status" /></td>
              <td>{{ formatDate(user.last_login_at) }}</td>
              <td>{{ formatDate(user.created_at) }}</td>
              <td>
                <div class="cell-actions">
                  <button class="button button-secondary button-small" type="button" :disabled="!userId(user)" @click="openDetail(user)">
                    <AppIcon name="eye" :size="15" />查看与管理
                  </button>
                </div>
              </td>
            </tr>
          </tbody>
        </table>
      </div>
      <PaginationBar v-if="!listError && users.length" :page="pagination.page" :page-size="pagination.pageSize" :total="pagination.total" :busy="listBusy" @change="changePage" />
    </section>

    <BaseModal :open="modal === 'create'" title="创建用户" description="初始密码仅随创建请求发送，不会出现在成功通知中。" :busy="actionBusy" @close="dismissModal">
      <form id="create-user-form" class="stack" @submit.prevent="createUser">
        <ErrorNotice :error="actionError" title="用户未创建" compact />
        <p v-if="validationError" class="validation-error" role="alert">{{ validationError }}</p>
        <div class="form-grid">
          <div class="field">
            <label for="create-username">用户名</label>
            <input id="create-username" v-model="createForm.username" class="input" name="username" autocomplete="off" required :disabled="actionBusy" />
          </div>
          <div class="field">
            <label for="create-display-name">显示名</label>
            <input id="create-display-name" v-model="createForm.display_name" class="input" autocomplete="off" required :disabled="actionBusy" />
          </div>
          <div class="field field-full">
            <label for="create-role">角色</label>
            <select id="create-role" v-model="createForm.role" class="select" required :disabled="actionBusy">
              <option value="admin">管理员</option>
              <option value="reviewer">复核员</option>
              <option value="user">普通用户</option>
            </select>
          </div>
          <div class="field">
            <label for="create-password">初始密码</label>
            <input id="create-password" v-model="createForm.password" class="input" type="password" autocomplete="new-password" required :disabled="actionBusy" />
          </div>
          <div class="field">
            <label for="create-password-confirm">确认初始密码</label>
            <input id="create-password-confirm" v-model="createForm.confirm" class="input" type="password" autocomplete="new-password" required :disabled="actionBusy" />
          </div>
        </div>
      </form>
      <template #footer>
        <button class="button button-secondary" type="button" :disabled="actionBusy" @click="dismissModal">取消</button>
        <button class="button button-primary" type="submit" form="create-user-form" :disabled="actionBusy">
          <span v-if="actionBusy" class="spinner" aria-hidden="true" />
          {{ actionBusy ? '正在创建' : '创建用户' }}
        </button>
      </template>
    </BaseModal>

    <BaseModal :open="modal === 'detail'" title="用户详情" :description="userLabel(target)" :busy="detailBusy" wide @close="dismissModal">
      <LoadingState v-if="detailBusy" label="正在读取用户详情" />
      <ErrorNotice v-else-if="detailError" :error="detailError" title="用户详情未能载入" @retry="loadDetail" />
      <div v-else-if="detail" class="stack">
        <dl class="definition-list">
          <div><dt>用户 ID</dt><dd class="mono">{{ userId(detail) }}</dd></div>
          <div><dt>用户名</dt><dd>{{ detail.username ?? '—' }}</dd></div>
          <div><dt>显示名</dt><dd>{{ detail.display_name ?? '—' }}</dd></div>
          <div><dt>角色</dt><dd>{{ roleLabels[detail.role] ?? detail.role ?? '—' }}</dd></div>
          <div><dt>状态</dt><dd><StatusBadge :status="detail.status" :label="userStatusLabels[detail.status] ?? detail.status" /></dd></div>
          <div><dt>需要修改密码</dt><dd>{{ booleanLabel(detail.must_change_password) }}</dd></div>
          <div><dt>最近登录</dt><dd>{{ formatDate(detail.last_login_at) }}</dd></div>
          <div><dt>密码修改时间</dt><dd>{{ formatDate(detail.password_changed_at) }}</dd></div>
          <div><dt>创建时间</dt><dd>{{ formatDate(detail.created_at) }}</dd></div>
          <div><dt>更新时间</dt><dd>{{ formatDate(detail.updated_at) }}</dd></div>
        </dl>
        <div class="detail-actions button-row">
          <button class="button button-secondary" type="button" @click="openEdit"><AppIcon name="edit" :size="16" />编辑资料</button>
          <button class="button button-secondary" type="button" @click="openReset"><AppIcon name="lock" :size="16" />重置临时密码</button>
          <button class="button button-clay" type="button" @click="openConfirm('revoke')"><AppIcon name="logout" :size="16" />撤销会话</button>
          <button v-if="detail.status !== 'disabled'" class="button button-danger" type="button" @click="openConfirm('disable')"><AppIcon name="warning" :size="16" />停用账号</button>
        </div>
      </div>
    </BaseModal>

    <BaseModal :open="modal === 'edit'" title="编辑用户" :description="userLabel(target)" :busy="actionBusy" @close="dismissModal">
      <form id="edit-user-form" class="stack" @submit.prevent="saveEdit">
        <ErrorNotice :error="actionError" title="用户资料未更新" compact />
        <div class="field">
          <label for="edit-display-name">显示名</label>
          <input id="edit-display-name" v-model="editForm.display_name" class="input" autocomplete="off" required :disabled="actionBusy" />
        </div>
        <div class="form-grid">
          <div class="field">
            <label for="edit-role">角色</label>
            <select id="edit-role" v-model="editForm.role" class="select" required :disabled="actionBusy">
              <option value="admin">管理员</option>
              <option value="reviewer">复核员</option>
              <option value="user">普通用户</option>
            </select>
          </div>
          <div class="field">
            <label for="edit-status">状态</label>
            <select id="edit-status" v-model="editForm.status" class="select" required :disabled="actionBusy">
              <option value="active">正常</option>
              <option value="disabled">已停用</option>
            </select>
          </div>
        </div>
      </form>
      <template #footer>
        <button class="button button-secondary" type="button" :disabled="actionBusy" @click="dismissModal">取消</button>
        <button class="button button-primary" type="submit" form="edit-user-form" :disabled="actionBusy">
          <span v-if="actionBusy" class="spinner" aria-hidden="true" />
          {{ actionBusy ? '正在保存' : '保存修改' }}
        </button>
      </template>
    </BaseModal>

    <BaseModal :open="modal === 'reset'" title="重置临时密码" :description="userLabel(target)" :busy="actionBusy" @close="dismissModal">
      <form id="reset-password-form" class="stack" @submit.prevent="resetPassword">
        <ErrorNotice :error="actionError" title="临时密码未重置" compact />
        <p v-if="validationError" class="validation-error" role="alert">{{ validationError }}</p>
        <div class="notice"><AppIcon name="info" :size="17" /><p>重置会撤销该用户的现有会话。临时密码不会显示在通知中，请通过安全渠道传递。</p></div>
        <div class="field">
          <label for="reset-password">临时密码</label>
          <input id="reset-password" v-model="resetForm.password" class="input" type="password" autocomplete="new-password" required :disabled="actionBusy" />
        </div>
        <div class="field">
          <label for="reset-password-confirm">确认临时密码</label>
          <input id="reset-password-confirm" v-model="resetForm.confirm" class="input" type="password" autocomplete="new-password" required :disabled="actionBusy" />
        </div>
      </form>
      <template #footer>
        <button class="button button-secondary" type="button" :disabled="actionBusy" @click="dismissModal">取消</button>
        <button class="button button-primary" type="submit" form="reset-password-form" :disabled="actionBusy">
          <span v-if="actionBusy" class="spinner" aria-hidden="true" />
          {{ actionBusy ? '正在重置' : '确认重置' }}
        </button>
      </template>
    </BaseModal>

    <BaseModal :open="modal === 'confirm'" :title="confirmKind === 'disable' ? '停用账号' : '撤销用户会话'" :description="userLabel(target)" :busy="actionBusy" @close="dismissModal">
      <ErrorNotice :error="actionError" :title="confirmKind === 'disable' ? '账号未停用' : '会话未撤销'" compact />
      <div class="notice notice-warning confirm-notice">
        <AppIcon name="warning" :size="18" />
        <p>{{ confirmKind === 'disable' ? '停用后该账号将处于 disabled 状态。此操作通过用户 PATCH API 完成。' : '将撤销该用户的现有会话，用户需要重新登录。' }}</p>
      </div>
      <template #footer>
        <button class="button button-secondary" type="button" :disabled="actionBusy" @click="dismissModal">取消</button>
        <button class="button button-danger" type="button" :disabled="actionBusy" @click="runConfirmedAction">
          <span v-if="actionBusy" class="spinner" aria-hidden="true" />
          {{ actionBusy ? '正在提交' : confirmKind === 'disable' ? '确认停用' : '确认撤销' }}
        </button>
      </template>
    </BaseModal>
  </div>
</template>

<style scoped>
.users-page {
  display: flex;
  flex-direction: column;
  gap: 18px;
}

.users-page :deep(.page-header) {
  margin-bottom: 6px;
}

.users-panel {
  overflow: hidden;
}

.users-table {
  min-width: 850px;
}

.user-identity {
  display: flex;
  min-width: 160px;
  flex-direction: column;
  gap: 5px;
}

.user-identity > span {
  color: var(--muted);
  font-size: 10px;
}

.panel-error {
  margin: 18px;
}

.detail-actions {
  padding-top: 18px;
  border-top: 1px solid var(--line-soft);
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

.confirm-notice {
  margin-top: 16px;
}

@media (max-width: 640px) {
  .detail-actions .button {
    width: 100%;
  }
}
</style>