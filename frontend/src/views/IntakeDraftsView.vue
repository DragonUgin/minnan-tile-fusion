<script setup>
import { computed, onMounted, reactive, ref, watch } from 'vue'
import { useRoute } from 'vue-router'
import { intakeDraftsApi } from '../api/resources.js'
import { DEFAULT_PAGE_SIZE } from '../constants.js'
import { useAuthStore } from '../stores/auth.js'
import { useUiStore } from '../stores/ui.js'
import { formatDate, listOf, shortId } from '../utils/format.js'
import AppIcon from '../components/AppIcon.vue'
import AssetImage from '../components/AssetImage.vue'
import BaseModal from '../components/BaseModal.vue'
import EmptyState from '../components/EmptyState.vue'
import ErrorNotice from '../components/ErrorNotice.vue'
import LoadingState from '../components/LoadingState.vue'
import PageHeader from '../components/PageHeader.vue'
import PaginationBar from '../components/PaginationBar.vue'
import StatusBadge from '../components/StatusBadge.vue'

const route = useRoute()
const auth = useAuthStore()
const ui = useUiStore()
const rows = ref([])
const page = ref(1)
const pageSize = ref(DEFAULT_PAGE_SIZE)
const total = ref(0)
const listBusy = ref(false)
const listError = ref(null)
const filterDraft = reactive({ status: 'pending' })
const filters = reactive({ status: 'pending' })
const detailOpen = ref(false)
const detailBusy = ref(false)
const detailError = ref(null)
const detail = ref(null)
const actionBusy = ref('')
const actionError = ref(null)
const approveForm = reactive({ proposed_code: '', proposed_name: '', description: '' })
const rejectForm = reactive({ reason: '' })

const statusLabels = { pending: '待双签', approved: '已入库', rejected: '已驳回', superseded: '已失效' }

const detailId = computed(() => detail.value?.draft_id ?? detail.value?.id ?? '')
const approvals = computed(() => detail.value?.approvals ?? {})
const myApproval = computed(() => approvals.value[auth.role] ?? {})
const bothApproved = computed(() => Boolean(approvals.value.reviewer?.user_id && approvals.value.admin?.user_id))
const canSign = computed(() => detail.value?.status === 'pending' && !myApproval.value.user_id)
const canReject = computed(() => detail.value?.status === 'pending')
const signActionLabel = computed(() => auth.role === 'admin' ? '以管理员身份签署' : '以复核员身份签署')

function approvalText(role) {
  const entry = approvals.value[role]
  if (!entry?.user_id) return '未签署'
  return `${entry.username ?? shortId(entry.user_id)} · ${formatDate(entry.approved_at)}`
}

async function loadDrafts() {
  listBusy.value = true
  listError.value = null
  try {
    const response = await intakeDraftsApi.list({
      page: page.value,
      page_size: pageSize.value,
      status: filters.status || undefined
    })
    const result = listOf(response.data)
    rows.value = result.items
    page.value = result.page
    pageSize.value = result.pageSize
    total.value = result.total
  } catch (error) {
    listError.value = error
  } finally {
    listBusy.value = false
  }
}

function applyFilters() {
  filters.status = filterDraft.status
  page.value = 1
  loadDrafts()
}

function changePage(value) {
  page.value = value
  loadDrafts()
}

async function loadDetail(id) {
  if (!id) return
  detailBusy.value = true
  detailError.value = null
  try {
    const response = await intakeDraftsApi.get(id)
    const body = response.data?.data ?? response.data
    detail.value = body?.draft ?? body
    Object.assign(approveForm, {
      proposed_code: detail.value?.proposed_code ?? '',
      proposed_name: detail.value?.proposed_name ?? '',
      description: detail.value?.intake_description ?? ''
    })
    rejectForm.reason = ''
    actionError.value = null
  } catch (error) {
    detailError.value = error
  } finally {
    detailBusy.value = false
  }
}

async function openDetail(draft) {
  detail.value = null
  detailError.value = null
  actionError.value = null
  detailOpen.value = true
  await loadDetail(draft.draft_id ?? draft.id)
}

async function approve() {
  if (!detailId.value || actionBusy.value || !canSign.value) return
  actionBusy.value = 'approve'
  actionError.value = null
  const payload = {}
  if (approveForm.proposed_code.trim()) payload.proposed_code = approveForm.proposed_code.trim()
  if (approveForm.proposed_name.trim()) payload.proposed_name = approveForm.proposed_name.trim()
  if (approveForm.description.trim()) payload.description = approveForm.description.trim()
  try {
    const response = await intakeDraftsApi.approve(detailId.value, payload)
    const body = response.data?.data ?? response.data
    detail.value = body?.draft ?? body
    if (detail.value?.status === 'approved') {
      ui.notify(`双签完成，已入库为图案 ${detail.value?.resulting_pattern?.code ?? ''}`, 'success')
    } else {
      ui.notify('已签署，等待另一角色补签后入库', 'info')
    }
    await loadDrafts()
  } catch (error) {
    actionError.value = error
    ui.notifyError(error)
  } finally {
    actionBusy.value = ''
  }
}

async function reject() {
  if (!detailId.value || actionBusy.value || !canReject.value) return
  actionBusy.value = 'reject'
  actionError.value = null
  try {
    const response = await intakeDraftsApi.reject(detailId.value, { reason: rejectForm.reason.trim() || null })
    const body = response.data?.data ?? response.data
    detail.value = body?.draft ?? body
    ui.notify('草稿已驳回，不会入库', 'success')
    await loadDrafts()
  } catch (error) {
    actionError.value = error
    ui.notifyError(error)
  } finally {
    actionBusy.value = ''
  }
}

watch(() => route.query.draft, value => {
  if (value) loadDetail(String(value))
})

onMounted(async () => {
  await loadDrafts()
  if (route.query.draft) await loadDetail(String(route.query.draft))
})
</script>

<template>
  <div class="stack intake-view">
    <PageHeader
      eyebrow="INTAKE REVIEW"
      title="待入库草稿"
      description="识别未命中数据库时生成草稿；入库需复核员与管理员双签，任何单一角色都不能独立入库。"
    >
      <template #actions>
        <button class="button button-secondary" type="button" :disabled="listBusy" @click="loadDrafts">
          <AppIcon name="refresh" :size="17" />刷新
        </button>
      </template>
    </PageHeader>

    <form class="filter-bar" @submit.prevent="applyFilters">
      <div class="field">
        <label for="intake-status">状态</label>
        <select id="intake-status" v-model="filterDraft.status" class="select">
          <option value="">全部状态</option>
          <option value="pending">待双签</option>
          <option value="approved">已入库</option>
          <option value="rejected">已驳回</option>
          <option value="superseded">已失效</option>
        </select>
      </div>
      <button class="button button-primary" type="submit" :disabled="listBusy">应用筛选</button>
    </form>

    <ErrorNotice :error="listError" @retry="loadDrafts" />

    <section class="panel">
      <div class="panel-header">
        <div>
          <h2 class="panel-title"><AppIcon name="import" :size="18" />草稿队列</h2>
          <p>来源任务与原图均来自服务端；双签进度按角色分别记录。</p>
        </div>
        <span class="tag">{{ total }} 条</span>
      </div>
      <LoadingState v-if="listBusy" label="正在读取待入库草稿" />
      <EmptyState v-else-if="!rows.length" icon="import" title="没有匹配的草稿" description="识别命中数据库时不会生成草稿；调整筛选条件后再试。" />
      <div v-else class="table-wrap">
        <table class="data-table">
          <thead>
            <tr><th>草稿</th><th>来源任务</th><th>文字说明</th><th>双签进度</th><th>状态</th><th>创建时间</th><th><span class="sr-only">操作</span></th></tr>
          </thead>
          <tbody>
            <tr v-for="draft in rows" :key="draft.draft_id ?? draft.id">
              <td>
                <button class="table-link name-button" type="button" @click="openDetail(draft)">
                  <strong class="mono">{{ shortId(draft.draft_id ?? draft.id) }}</strong><AppIcon name="arrow" :size="14" />
                </button>
                <div v-if="draft.proposed_code" class="cell-subtitle mono">{{ draft.proposed_code }}</div>
              </td>
              <td><RouterLink class="mono table-link" :to="{ name: 'task-detail', params: { taskId: draft.task_id } }">{{ shortId(draft.task_id) }}</RouterLink></td>
              <td><span class="truncate">{{ draft.intake_description || '未提供说明' }}</span></td>
              <td>
                <span class="approval-chip" :class="{ 'approval-done': draft.approvals?.reviewer?.user_id }">复核员 {{ draft.approvals?.reviewer?.user_id ? '已签' : '待签' }}</span>
                <span class="approval-chip" :class="{ 'approval-done': draft.approvals?.admin?.user_id }">管理员 {{ draft.approvals?.admin?.user_id ? '已签' : '待签' }}</span>
              </td>
              <td><StatusBadge :status="draft.status" :label="statusLabels[draft.status] ?? draft.status" /></td>
              <td>{{ formatDate(draft.created_at) }}</td>
              <td>
                <div class="cell-actions">
                  <button class="icon-button" type="button" title="查看详情" aria-label="查看详情" @click="openDetail(draft)"><AppIcon name="eye" :size="17" /></button>
                </div>
              </td>
            </tr>
          </tbody>
        </table>
      </div>
      <PaginationBar v-if="!listBusy && total" :page="page" :page-size="pageSize" :total="total" :busy="listBusy" @change="changePage" />
    </section>

    <BaseModal :open="detailOpen" title="待入库草稿详情" :busy="detailBusy" wide @close="detailOpen = false">
      <ErrorNotice :error="detailError" title="草稿详情读取失败" compact @retry="loadDetail(detailId)" />
      <LoadingState v-if="detailBusy" label="正在读取草稿详情" />
      <div v-else-if="detail" class="stack">
        <div class="draft-top">
          <div class="draft-thumb"><AssetImage :asset-id="detail.source_asset_id" alt="待入库草稿来源花砖图像" /></div>
          <div class="stack">
            <div>
              <span class="eyebrow mono">{{ shortId(detailId) }}</span>
              <h3 class="detail-title">{{ detail.proposed_name || detail.intake_description || '未命名待入库纹样' }}</h3>
              <p class="detail-description">{{ detail.intake_description || '上传时未提供文字说明。' }}</p>
            </div>
            <dl class="definition-list">
              <div><dt>状态</dt><dd><StatusBadge :status="detail.status" :label="statusLabels[detail.status] ?? detail.status" /></dd></div>
              <div><dt>来源任务</dt><dd><RouterLink class="mono table-link" :to="{ name: 'task-detail', params: { taskId: detail.task_id } }">{{ detail.task_id }}</RouterLink></dd></div>
              <div><dt>来源文件</dt><dd>{{ detail.source_asset?.original_filename ?? '—' }}</dd></div>
              <div v-if="detail.proposed_code"><dt>建议编码</dt><dd class="mono">{{ detail.proposed_code }}</dd></div>
              <div v-if="detail.resulting_pattern"><dt>入库图案</dt><dd class="mono">{{ detail.resulting_pattern.code }} · {{ detail.resulting_pattern.name }}</dd></div>
              <div v-if="detail.decision_note"><dt>驳回原因</dt><dd>{{ detail.decision_note }}</dd></div>
            </dl>
          </div>
        </div>

        <section class="approval-section">
          <div class="section-heading"><div><h3>双签进度</h3><p>复核员与管理员各签署一次；两签齐备后自动入库为图案。</p></div><span class="tag">{{ bothApproved ? '双签完成' : '等待双签' }}</span></div>
          <div class="approval-grid">
            <div class="approval-card" :class="{ 'approval-done': approvals.reviewer?.user_id }">
              <span>复核员</span><strong>{{ approvalText('reviewer') }}</strong>
            </div>
            <div class="approval-card" :class="{ 'approval-done': approvals.admin?.user_id }">
              <span>管理员</span><strong>{{ approvalText('admin') }}</strong>
            </div>
          </div>
        </section>

        <ErrorNotice :error="actionError" title="审批操作未完成" compact />

        <form v-if="canSign" class="approve-form" @submit.prevent="approve">
          <div class="field">
            <label for="intake-code">建议编码</label>
            <input id="intake-code" v-model="approveForm.proposed_code" class="input mono" maxlength="64" :disabled="Boolean(actionBusy)" placeholder="留空则自动生成 INTAKE-xxxxxxxx">
          </div>
          <div class="field">
            <label for="intake-name">纹样名称</label>
            <input id="intake-name" v-model="approveForm.proposed_name" class="input" maxlength="128" :disabled="Boolean(actionBusy)" placeholder="留空则取文字说明前 60 字">
          </div>
          <div class="field field-full">
            <label for="intake-description">入库描述</label>
            <textarea id="intake-description" v-model="approveForm.description" class="textarea" maxlength="2000" :disabled="Boolean(actionBusy)" placeholder="将写入图案档案的说明" />
          </div>
          <div class="button-row field-full">
            <button class="button button-primary" type="submit" :disabled="Boolean(actionBusy)"><span v-if="actionBusy === 'approve'" class="spinner" />{{ signActionLabel }}</button>
          </div>
        </form>
        <div v-else-if="detail.status === 'pending'" class="notice"><AppIcon name="check" :size="17" /><p>当前角色已签署，等待另一角色补签。</p></div>

        <form v-if="canReject" class="reject-form" @submit.prevent="reject">
          <div class="field field-full">
            <label for="intake-reject">驳回原因（可选）</label>
            <input id="intake-reject" v-model="rejectForm.reason" class="input" maxlength="2000" :disabled="Boolean(actionBusy)" placeholder="说明为何不入库">
          </div>
          <button class="button button-danger" type="submit" :disabled="Boolean(actionBusy)"><span v-if="actionBusy === 'reject'" class="spinner" />驳回草稿</button>
        </form>
      </div>
    </BaseModal>
  </div>
</template>

<style scoped>
.intake-view { min-width: 0; }
.name-button { max-width: 100%; padding: 0; border: 0; background: transparent; cursor: pointer; text-align: left; }
.cell-subtitle { max-width: 220px; margin-top: 6px; color: var(--muted); font-size: 11px; }
.approval-chip { display: inline-flex; margin: 0 6px 4px 0; padding: 2px 8px; color: var(--muted); border: 1px solid var(--line); border-radius: 999px; font-size: 10px; white-space: nowrap; }
.approval-chip.approval-done { color: var(--green); border-color: rgba(111, 196, 160, .35); background: rgba(111, 196, 160, .08); }
.draft-top { display: grid; grid-template-columns: minmax(0, 280px) minmax(0, 1fr); gap: 18px; }
.draft-thumb { overflow: hidden; border: 1px solid var(--line); border-radius: 10px; background: #0a0f18; }
.draft-thumb :deep(.asset-image) { min-height: 240px; }
.detail-title { margin: 6px 0 8px; font-size: 20px; }
.detail-description { margin: 0; color: var(--text-soft); font-size: 13px; line-height: 1.8; white-space: pre-wrap; }
.approval-section { overflow: hidden; border: 1px solid var(--line); border-radius: 11px; }
.section-heading { display: flex; align-items: center; justify-content: space-between; gap: 14px; padding: 14px 16px; border-bottom: 1px solid var(--line-soft); }
.section-heading h3 { margin: 0 0 5px; font-size: 14px; }
.section-heading p { margin: 0; color: var(--muted); font-size: 11px; }
.approval-grid { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 12px; padding: 14px 16px; }
.approval-card { display: flex; flex-direction: column; gap: 6px; padding: 12px; border: 1px solid var(--line); border-radius: 9px; background: rgba(8, 13, 21, .5); }
.approval-card span { color: var(--muted); font-size: 10px; }
.approval-card strong { font-size: 12px; }
.approval-card.approval-done { border-color: rgba(111, 196, 160, .35); background: rgba(111, 196, 160, .06); }
.approve-form { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 12px; padding: 16px; border: 1px solid var(--line); border-radius: 11px; }
.reject-form { display: flex; align-items: end; gap: 12px; padding: 16px; border: 1px solid rgba(224, 111, 111, .25); border-radius: 11px; background: rgba(224, 111, 111, .04); }
.reject-form .field { flex: 1; }
@media (max-width: 900px) { .draft-top { grid-template-columns: 1fr; } .approve-form { grid-template-columns: 1fr; } .approval-grid { grid-template-columns: 1fr; } }
</style>