<script setup>
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { useRoute } from 'vue-router'
import { tasksApi, usersApi } from '../api/resources.js'
import { useAuthStore } from '../stores/auth.js'
import { useUiStore } from '../stores/ui.js'
import { assetIdOf, attemptFrom, candidatesFrom, currentVersionFrom, modelFrom, operationLabel, originalAssetFrom, qualityFrom, taskFrom, topReferenceFrom } from '../utils/review.js'
import { formatBytes, formatDate, formatNumber, listOf, shortId } from '../utils/format.js'
import AppIcon from '../components/AppIcon.vue'
import AssetImage from '../components/AssetImage.vue'
import BaseModal from '../components/BaseModal.vue'
import CandidatePanel from '../components/CandidatePanel.vue'
import EmptyState from '../components/EmptyState.vue'
import ErrorNotice from '../components/ErrorNotice.vue'
import ExportDialog from '../components/ExportDialog.vue'
import LoadingState from '../components/LoadingState.vue'
import PageHeader from '../components/PageHeader.vue'
import StatusBadge from '../components/StatusBadge.vue'

const route = useRoute()
const auth = useAuthStore()
const ui = useUiStore()
const detail = ref(null)
const attempts = ref([])
const versions = ref([])
const attemptsTotal = ref(0)
const versionsTotal = ref(0)
const loading = ref(true)
const loadError = ref(null)
const attemptsError = ref(null)
const versionsError = ref(null)
const loadedTaskId = ref('')
const selectedAttemptId = ref('')
const attemptDetail = ref(null)
const attemptBusy = ref(false)
const attemptError = ref(null)
const selectedVersionId = ref('')
const versionDetail = ref(null)
const versionBusy = ref(false)
const versionError = ref(null)
const actionBusy = ref('')
const actionError = ref(null)
const pendingAction = ref('')
const assignOpen = ref(false)
const reviewers = ref([])
const reviewerBusy = ref(false)
const reviewerError = ref(null)
const selectedReviewerId = ref('')
const exportOpen = ref(false)
let loadSerial = 0
let attemptSerial = 0
let versionSerial = 0
let reviewerSerial = 0

const actionCopy = {
  release: { title: '释放复核', description: '释放后任务回到复核队列，服务端将重新校验 assigned 权限与锁版本。', success: '任务已释放回复核队列' },
  cancel: { title: '取消任务', description: '取消会终止活动任务，操作权限和当前状态由服务端最终判定。', success: '任务已取消' },
  retry: { title: '重试失败任务', description: '将基于服务端任务上下文创建新的识别 attempt，不会伪造识别结果。', success: '重试请求已提交' },
  archive: { title: '归档任务', description: '仅 COMPLETED 或 CANCELLED 任务可请求归档；普通用户的 owner 权限由服务端最终决定。', success: '任务已归档' }
}

const taskId = computed(() => String(route.params.taskId ?? ''))
const task = computed(() => taskFrom(detail.value))
const status = computed(() => task.value.status ?? '')
const lockVersion = computed(() => task.value.lock_version ?? 0)
const originalAsset = computed(() => originalAssetFrom(detail.value))
const currentVersion = computed(() => currentVersionFrom(detail.value))
const originalAssetId = computed(() => assetIdOf(originalAsset.value) ?? task.value.original_asset_id ?? '')
const currentVersionId = computed(() => currentVersion.value?.version_id ?? currentVersion.value?.asset_version_id ?? currentVersion.value?.id ?? task.value.current_version_id ?? task.value.asset_version_id ?? '')
const assigneeId = computed(() => task.value.assigned_reviewer_id ?? task.value.assignee_id ?? task.value.reviewer_id ?? task.value.assignee?.user_id ?? task.value.assignee?.id ?? task.value.reviewer?.user_id ?? task.value.reviewer?.id ?? '')
const assigneeName = computed(() => task.value.assignee?.display_name ?? task.value.assignee_name ?? task.value.assigned_reviewer_name ?? task.value.reviewer?.display_name ?? '')
const finalPattern = computed(() => task.value.final_pattern?.name ?? task.value.final_pattern_name ?? task.value.final_pattern_code ?? task.value.final_pattern?.code ?? '')
const intakeDescription = computed(() => task.value.intake_description ?? task.value.description ?? '')
const matchDecision = computed(() => task.value.match_decision ?? selectedAttempt.value?.match_decision ?? '')
const matchedPattern = computed(() => task.value.matched_pattern ?? selectedAttempt.value?.matched_pattern ?? null)
const matchDecisionDetail = computed(() => {
  const detail =
    attemptDetail.value?.match_decision_detail ??
    selectedAttempt.value?.match_decision_detail ??
    attemptFrom(detail.value)?.match_decision_detail ??
    task.value.match_decision_detail
  if (detail && typeof detail === 'object') return detail
  return matchDecision.value ? { decision: matchDecision.value } : {}
})
// 三态：match / candidate / novel；缺省按 novel 处理，避免旧任务丢失提示
const matchLevel = computed(() => String(matchDecisionDetail.value?.level ?? ''))
const showMissNotice = computed(() => matchDecision.value === 'DB_MISS' && matchLevel.value !== 'candidate')
const matchDecisionLabel = computed(() => {
  const level = matchDecisionDetail.value?.level
  if (level === 'match') return '命中纹样'
  if (level === 'candidate') return '候选项（需人工确认）'
  if (level === 'novel') return '新纹样'
  return matchDecision.value === 'DB_HIT' ? '命中数据库' : matchDecision.value === 'DB_MISS' ? '未命中数据库' : matchDecision.value || '—'
})
const intakeDraftId = computed(() => task.value.intake_draft_id ?? '')
const canOwnerAction = computed(() => auth.isAdmin || auth.role === 'user')
const canCancel = computed(() => canOwnerAction.value && ['UPLOADED', 'RECOGNIZING', 'REVIEW_QUEUED', 'REVIEWING', 'RECOGNIZING_REVISION'].includes(status.value))
const canRelease = computed(() => auth.canReview && status.value === 'REVIEWING')
const canRetry = computed(() => canOwnerAction.value && status.value === 'FAILED')
const canArchive = computed(() => canOwnerAction.value && ['COMPLETED', 'CANCELLED'].includes(status.value))
const canOpenReview = computed(() => auth.canReview && !['ARCHIVED', 'CANCELLED'].includes(status.value))
const hasActions = computed(() => auth.isAdmin || canRelease.value || canCancel.value || canRetry.value || canArchive.value)
const selectedAttempt = computed(() => attemptFrom(attemptDetail.value) ?? {})
const attemptWarnings = computed(() => {
  const value = attemptDetail.value?.warnings ?? selectedAttempt.value?.warnings ?? []
  return Array.isArray(value) ? value : []
})
const selectedVersion = computed(() => versionDetail.value?.version ?? versionDetail.value?.asset_version ?? versionDetail.value ?? {})
const selectedVersionAsset = computed(() => selectedVersion.value?.asset ?? selectedVersion.value?.derived_asset ?? versionDetail.value?.derived_asset ?? versionDetail.value?.asset ?? null)
const selectedVersionAssetId = computed(() => assetIdOf(selectedVersionAsset.value) ?? selectedVersion.value?.asset_id ?? selectedVersion.value?.derived_asset_id ?? '')
const versionOperations = computed(() => {
  const value = selectedVersion.value?.operations ?? selectedVersion.value?.operation_chain ?? versionDetail.value?.operations ?? []
  return Array.isArray(value) ? value : []
})
const feedback = computed(() => detail.value?.sample_reflow ?? detail.value?.reflow_sample ?? detail.value?.sample_feedback ?? detail.value?.reflow ?? task.value.sample_reflow ?? task.value.reflow_sample ?? task.value.sample_feedback ?? task.value.reflow ?? null)
const feedbackSampleId = computed(() => detail.value?.reflow_sample_id ?? task.value.reflow_sample_id ?? feedback.value?.sample_id ?? feedback.value?.id ?? '')
const feedbackReason = computed(() => detail.value?.reflow_unavailable_reason ?? detail.value?.sample_reflow_reason ?? task.value.reflow_unavailable_reason ?? task.value.sample_reflow_reason ?? feedback.value?.ineligible_reason ?? feedback.value?.unavailable_reason ?? feedback.value?.reason ?? '')
const hasFeedback = computed(() => Boolean(feedback.value || feedbackSampleId.value || feedbackReason.value))
const topReference = computed(() => topReferenceFrom(attemptDetail.value ? candidatesFrom(attemptDetail.value) : candidatesFrom(detail.value), matchDecisionDetail.value))
const referenceImageFailed = ref(false)
const referenceImageLoaded = ref(false)
watch(() => topReference.value?.imageUrl, () => {
  referenceImageFailed.value = false
  referenceImageLoaded.value = false
})
function onReferenceImageLoad() { referenceImageLoaded.value = true }
function onReferenceImageError() { referenceImageFailed.value = true; referenceImageLoaded.value = false }

const versionRows = computed(() => {
  const ids = new Set(versions.value.map(item => versionId(item)).filter(Boolean))
  const grouped = new Map()
  versions.value.forEach(item => {
    const parent = parentVersionId(item)
    const key = parent && ids.has(parent) ? parent : ''
    if (!grouped.has(key)) grouped.set(key, [])
    grouped.get(key).push(item)
  })
  const rows = []
  const visited = new Set()
  function visit(item, depth) {
    const id = versionId(item)
    if (!id || visited.has(id)) return
    visited.add(id)
    rows.push({ item, id, depth })
    ;(grouped.get(id) ?? []).forEach(child => visit(child, depth + 1))
  }
  ;(grouped.get('') ?? []).forEach(item => visit(item, 0))
  versions.value.forEach(item => visit(item, 0))
  return rows
})

function attemptId(value) {
  return value?.attempt_id ?? value?.id ?? ''
}

function versionId(value) {
  return value?.version_id ?? value?.asset_version_id ?? value?.id ?? ''
}

function parentVersionId(value) {
  return value?.parent_version_id ?? value?.parent_asset_version_id ?? value?.parent_id ?? value?.base_version_id ?? ''
}

function reviewerId(value) {
  return value?.user_id ?? value?.id ?? ''
}

function isConflict(error) {
  return error?.status === 409 || error?.code === 'LOCK_VERSION_CONFLICT'
}

async function load() {
  const id = taskId.value
  if (!id) return
  const serial = ++loadSerial
  const changed = loadedTaskId.value !== id
  if (changed) {
    detail.value = null
    selectedAttemptId.value = ''
    selectedVersionId.value = ''
    attemptDetail.value = null
    versionDetail.value = null
    pendingAction.value = ''
    assignOpen.value = false
  }
  loading.value = true
  loadError.value = null
  attemptsError.value = null
  versionsError.value = null
  attemptSerial += 1
  versionSerial += 1
  try {
    const [taskResult, attemptResult, versionResult] = await Promise.allSettled([
      tasksApi.get(id),
      tasksApi.attempts(id, { page: 1, page_size: 100 }),
      tasksApi.versions(id, { page: 1, page_size: 100 })
    ])
    if (serial !== loadSerial) return
    if (taskResult.status === 'rejected') {
      detail.value = null
      attempts.value = []
      versions.value = []
      attemptsTotal.value = 0
      versionsTotal.value = 0
      loadError.value = taskResult.reason
      return
    }
    detail.value = taskResult.value.data
    loadedTaskId.value = id
    if (attemptResult.status === 'fulfilled') {
      const result = listOf(attemptResult.value.data)
      attempts.value = result.items
      attemptsTotal.value = result.total
    } else {
      attempts.value = []
      attemptsTotal.value = 0
      attemptsError.value = attemptResult.reason
    }
    if (versionResult.status === 'fulfilled') {
      const result = listOf(versionResult.value.data)
      versions.value = result.items
      versionsTotal.value = result.total
    } else {
      versions.value = []
      versionsTotal.value = 0
      versionsError.value = versionResult.reason
    }
    const preferred = selectedAttemptId.value
    const latest = attemptId(attemptFrom(detail.value))
    const preferredItem = attempts.value.find(item => attemptId(item) === preferred)
    const nextAttempt = attemptId(preferredItem)
      || (attempts.value.some(item => attemptId(item) === latest) ? latest : '')
      || attemptId(attempts.value[0])
    selectedAttemptId.value = nextAttempt || ''
    attemptDetail.value = null
    attemptError.value = null
    versionDetail.value = null
    versionError.value = null
    selectedVersionId.value = ''
    if (nextAttempt) await loadAttempt(nextAttempt)
  } finally {
    if (serial === loadSerial) loading.value = false
  }
}

async function loadAttempt(id) {
  if (!id) return
  const serial = ++attemptSerial
  const routeId = taskId.value
  selectedAttemptId.value = id
  attemptBusy.value = true
  attemptError.value = null
  attemptDetail.value = null
  try {
    const response = await tasksApi.attempt(routeId, id)
    if (serial !== attemptSerial || routeId !== taskId.value) return
    attemptDetail.value = response.data
  } catch (error) {
    if (serial === attemptSerial) attemptError.value = error
  } finally {
    if (serial === attemptSerial) attemptBusy.value = false
  }
}

async function loadVersion(id) {
  if (!id) return
  const serial = ++versionSerial
  const routeId = taskId.value
  selectedVersionId.value = id
  versionBusy.value = true
  versionError.value = null
  versionDetail.value = null
  try {
    const response = await tasksApi.version(routeId, id)
    if (serial !== versionSerial || routeId !== taskId.value) return
    versionDetail.value = response.data
  } catch (error) {
    if (serial === versionSerial) versionError.value = error
  } finally {
    if (serial === versionSerial) versionBusy.value = false
  }
}

function openAction(kind) {
  if (actionBusy.value) return
  actionError.value = null
  pendingAction.value = kind
}

function closeAction() {
  if (actionBusy.value) return
  pendingAction.value = ''
  actionError.value = null
}

async function runAction() {
  const kind = pendingAction.value
  if (!kind || actionBusy.value) return
  actionBusy.value = kind
  actionError.value = null
  try {
    const response = await tasksApi[kind](taskId.value, { expected_lock_version: lockVersion.value })
    pendingAction.value = ''
    ui.notify(actionCopy[kind].success, 'success', `request_id: ${response.requestId}`)
    await load()
  } catch (error) {
    actionError.value = error
    if (isConflict(error)) await load()
  } finally {
    actionBusy.value = ''
  }
}

async function loadReviewers() {
  const serial = ++reviewerSerial
  reviewerBusy.value = true
  reviewerError.value = null
  try {
    const firstResponse = await usersApi.list({ role: 'reviewer', page: 1, page_size: 100 })
    if (serial !== reviewerSerial) return
    const first = listOf(firstResponse.data)
    const items = [...first.items]
    const pages = Math.max(1, Math.ceil(first.total / first.pageSize))
    for (let page = 2; page <= pages; page += 1) {
      const response = await usersApi.list({ role: 'reviewer', page, page_size: first.pageSize })
      if (serial !== reviewerSerial) return
      items.push(...listOf(response.data).items)
    }
    const unique = new Map()
    items.forEach(item => {
      const id = reviewerId(item)
      if (id && item.role === 'reviewer' && item.status !== 'disabled' && !unique.has(id)) unique.set(id, item)
    })
    reviewers.value = [...unique.values()]
    if (assigneeId.value && unique.has(assigneeId.value)) selectedReviewerId.value = assigneeId.value
  } catch (error) {
    if (serial === reviewerSerial) {
      reviewers.value = []
      reviewerError.value = error
    }
  } finally {
    if (serial === reviewerSerial) reviewerBusy.value = false
  }
}

function openAssign() {
  if (actionBusy.value) return
  actionError.value = null
  reviewerError.value = null
  selectedReviewerId.value = assigneeId.value || ''
  assignOpen.value = true
  loadReviewers()
}

function closeAssign() {
  if (actionBusy.value) return
  assignOpen.value = false
  reviewerSerial += 1
  reviewerBusy.value = false
  actionError.value = null
}

async function submitAssign() {
  if (!selectedReviewerId.value || actionBusy.value) return
  actionBusy.value = 'assign'
  actionError.value = null
  try {
    const response = await tasksApi.assign(taskId.value, {
      reviewer_id: selectedReviewerId.value,
      expected_lock_version: lockVersion.value
    })
    assignOpen.value = false
    ui.notify(assigneeId.value ? '任务已重分派' : '任务已分派', 'success', `request_id: ${response.requestId}`)
    await load()
  } catch (error) {
    actionError.value = error
    if (isConflict(error)) await load()
  } finally {
    actionBusy.value = ''
  }
}

watch(() => route.params.taskId, () => {
  if (route.name === 'task-detail') load()
}, { immediate: true })

onBeforeUnmount(() => {
  loadSerial += 1
  attemptSerial += 1
  versionSerial += 1
  reviewerSerial += 1
})
</script>

<template>
  <div class="stack task-detail-view">
    <PageHeader eyebrow="TASK DOSSIER" :title="`任务 ${shortId(taskId)}`" description="原图、派生版本、识别 attempt 与生命周期操作均来自授权 API。">
      <template #actions>
        <RouterLink class="button button-ghost" :to="{ name: 'tasks' }">返回任务列表</RouterLink>
        <button class="button button-secondary" type="button" :disabled="loading" @click="load"><AppIcon name="refresh" :size="16" />{{ loading ? '正在刷新' : '刷新' }}</button>
        <button class="button button-secondary" type="button" :disabled="!detail" @click="exportOpen = true"><AppIcon name="exports" :size="16" />导出当前任务</button>
        <RouterLink v-if="detail && canOpenReview" class="button button-primary" :to="{ name: 'review-workspace', params: { taskId } }"><AppIcon name="review" :size="16" />进入复核工作台</RouterLink>
      </template>
    </PageHeader>

    <ErrorNotice v-if="loadError" :error="loadError" title="任务详情未能载入" retryable @retry="load" />
    <LoadingState v-if="loading && !detail" label="正在读取任务、版本树与 attempt 历史" />

    <template v-else-if="detail">
      <section class="panel">
        <div class="panel-body summary-body">
          <div class="summary-heading">
            <div><span class="eyebrow">TASK / {{ shortId(taskId) }}</span><h2>{{ task.original_filename ?? task.original_asset?.original_filename ?? task.filename ?? '未提供原始文件名' }}</h2><p class="mono">{{ taskId }}</p></div>
            <StatusBadge :status="status" />
          </div>
          <dl class="definition-list summary-grid">
            <div><dt>最终类别</dt><dd>{{ finalPattern || '—' }}<span v-if="task.final_outcome === 'unable_to_determine'"> · 无法确定</span></dd></div>
            <div><dt>数据库判定</dt><dd>{{ matchDecisionLabel }}<template v-if="matchedPattern"> · <span class="mono">{{ matchedPattern.code ?? matchedPattern.pattern_code ?? '' }}</span> {{ matchedPattern.name ?? matchedPattern.pattern_name ?? '' }}</template></dd></div>
            <div><dt>文字说明</dt><dd>{{ intakeDescription || '未提供（可选）' }}</dd></div>
            <div><dt>锁版本</dt><dd><span class="tag mono">v{{ lockVersion }}</span></dd></div>
            <div><dt>复核员</dt><dd>{{ assigneeName || assigneeId || '未分派' }}</dd></div>
            <div><dt>Owner</dt><dd class="mono">{{ task.owner?.display_name ?? task.owner_name ?? task.owner_id ?? task.user_id ?? '—' }}</dd></div>
            <div><dt>创建时间</dt><dd>{{ formatDate(task.created_at) }}</dd></div>
            <div><dt>更新时间</dt><dd>{{ formatDate(task.updated_at) }}</dd></div>
            <div><dt>当前版本</dt><dd class="mono">{{ currentVersionId || '—' }}</dd></div>
            <div><dt>内容 SHA-256</dt><dd class="mono hash-value">{{ task.content_sha256 ?? originalAsset?.sha256 ?? '—' }}</dd></div>
          </dl>
        </div>
      </section>

      <div v-if="showMissNotice" class="notice notice-warning">
        <AppIcon name="import" :size="17" />
        <p>识别未命中数据库，已生成待入库草稿{{ intakeDraftId ? ` ${shortId(intakeDraftId)}` : '' }}；需复核员与管理员双签后才会入库为图案。<RouterLink class="table-link" :to="{ name: 'intake-drafts', query: intakeDraftId ? { draft: intakeDraftId } : {} }">前往待入库草稿</RouterLink></p>
      </div>

      <ErrorNotice v-if="actionError && !pendingAction && !assignOpen" :error="actionError" title="任务操作未完成" compact />

      <section v-if="hasActions" class="panel">
        <div class="panel-header"><div><h2>任务操作</h2><p>所有写操作携带 expected_lock_version；发生冲突后自动重新读取任务。</p></div><span v-if="actionBusy" class="tag">正在提交 {{ actionBusy }}</span></div>
        <div class="panel-body action-buttons">
          <button v-if="auth.isAdmin" class="button button-primary" type="button" :disabled="Boolean(actionBusy)" @click="openAssign"><AppIcon name="users" :size="16" />{{ assigneeId ? '重分派 reviewer' : '分派 reviewer' }}</button>
          <button v-if="canRelease" class="button button-secondary" type="button" :disabled="Boolean(actionBusy)" @click="openAction('release')">释放复核</button>
          <button v-if="canCancel" class="button button-danger" type="button" :disabled="Boolean(actionBusy)" @click="openAction('cancel')">取消任务</button>
          <button v-if="canRetry" class="button button-clay" type="button" :disabled="Boolean(actionBusy)" @click="openAction('retry')"><AppIcon name="retry" :size="16" />重试 FAILED 任务</button>
          <button v-if="canArchive" class="button button-secondary" type="button" :disabled="Boolean(actionBusy)" @click="openAction('archive')"><AppIcon name="archive" :size="16" />归档任务</button>
        </div>
      </section>

      <section class="panel">
        <div class="panel-header asset-header">
          <div><h2>原始资产</h2><p>原始资产保持不变，系统不覆盖原图；派生处理图只在复核工作台按版本查看。</p></div>
        </div>
        <div class="panel-body asset-compare asset-single">
          <article class="asset-detail-card">
            <div class="asset-card-heading"><strong>原始资产</strong><span class="tag">original</span></div>
            <AssetImage :asset-id="originalAssetId" alt="任务原始花砖图像" />
            <dl>
            <div><dt>资产 ID</dt><dd class="mono">{{ originalAssetId || '—' }}</dd></div>
            <div><dt>文件名</dt><dd>{{ originalAsset?.original_filename ?? task.original_filename ?? '—' }}</dd></div>
            <div><dt>媒体类型 / 大小</dt><dd>{{ originalAsset?.media_type ?? originalAsset?.mime_type ?? '—' }} · {{ formatBytes(originalAsset?.byte_size ?? originalAsset?.size_bytes) }}</dd></div>
            <div><dt>尺寸</dt><dd>{{ originalAsset?.width ?? '—' }} × {{ originalAsset?.height ?? '—' }}</dd></div>
            <div><dt>SHA-256</dt><dd class="mono">{{ originalAsset?.sha256 ?? originalAsset?.content_sha256 ?? task.content_sha256 ?? '—' }}</dd></div>
            </dl>
          </article>
        </div>
        <div v-if="topReference" class="reference-card">
          <div class="reference-card-header">
            <span class="eyebrow">DATABASE MATCH / 数据库参考纹样</span>
            <span class="tag mono">TOP-1 · RANK {{ topReference.rank ?? '—' }}</span>
          </div>
          <div class="reference-card-body">
            <div class="reference-thumb">
              <a :href="topReference.imageUrl" target="_blank" rel="noopener">
                <img v-show="!referenceImageFailed" :src="topReference.imageUrl" :alt="`数据库参考纹样 ${topReference.patternName || topReference.patternCode || topReference.originalFilename || ''}`" :class="{ 'is-ready': referenceImageLoaded }" @load="onReferenceImageLoad" @error="onReferenceImageError" />
              </a>
              <div v-if="referenceImageFailed" class="reference-thumb-state">
                <AppIcon name="warning" :size="18" />
                <span>参考图未能载入</span>
                <small>可尝试使用“打开参考图”在新窗口查看</small>
              </div>
              <div v-else-if="!referenceImageLoaded" class="reference-thumb-state">
                <span class="spinner" />
                <span>正在读取参考图</span>
              </div>
            </div>
            <div class="reference-info">
              <div class="reference-title"><strong class="mono">{{ topReference.patternCode || '—' }}</strong><span>{{ topReference.patternName || '未提供图案名' }}</span></div>
              <dl class="reference-meta">
                <div><dt>档号</dt><dd class="mono">{{ topReference.archiveNo || '—' }}</dd></div>
                <div><dt>文件名</dt><dd>{{ topReference.originalFilename || '—' }}</dd></div>
                <div><dt>Top-1 距离</dt><dd class="mono">{{ formatNumber(topReference.distance) }}</dd></div>
              </dl>
              <p class="reference-note">距离，非概率；需人工确认。</p>
              <a class="reference-link" :href="topReference.imageUrl" target="_blank" rel="noopener">打开参考图<AppIcon name="arrow" :size="14" /></a>
            </div>
          </div>
        </div>
      </section>

      <div class="history-layout">
        <section class="panel history-panel">
          <div class="panel-header"><div><h2>版本树</h2><p>点击节点读取操作链、父版本与派生资产。</p></div><span class="tag">{{ versionsTotal }} 个版本</span></div>
          <div class="panel-body">
            <ErrorNotice v-if="versionsError" :error="versionsError" title="版本树读取失败" compact retryable @retry="load" />
            <EmptyState v-else-if="!versions.length" title="未返回版本记录" description="任务详情已读取，但版本接口没有可显示的版本节点。" />
            <div v-else class="version-list">
              <button v-for="row in versionRows" :key="row.id" class="version-node" :class="{ 'version-current': row.id === currentVersionId, 'version-selected': row.id === selectedVersionId }" type="button" :style="{ paddingLeft: `${12 + row.depth * 20}px` }" :disabled="versionBusy" @click="loadVersion(row.id)">
                <span class="tree-mark">{{ row.depth ? '└' : '◆' }}</span>
                <span class="version-copy"><strong class="mono">{{ shortId(row.id) }}</strong><small>{{ row.item.version_type ?? row.item.kind ?? (parentVersionId(row.item) ? '派生版本' : '基线版本') }} · {{ formatDate(row.item.created_at) }}</small></span>
                <span v-if="row.id === currentVersionId" class="tag">当前</span>
              </button>
            </div>
            <p v-if="versionsTotal > versions.length" class="field-hint">当前显示 {{ versions.length }} / {{ versionsTotal }} 个由本页 API 返回的版本。</p>
            <div v-if="selectedVersionId" class="version-detail">
              <LoadingState v-if="versionBusy" label="正在读取版本详情" />
              <ErrorNotice v-else-if="versionError" :error="versionError" title="版本详情读取失败" compact retryable @retry="loadVersion(selectedVersionId)" />
              <div v-else-if="versionDetail" class="stack">
                <dl class="definition-list compact-definitions">
                  <div><dt>版本 ID</dt><dd class="mono">{{ versionId(selectedVersion) || selectedVersionId }}</dd></div>
                  <div><dt>父版本</dt><dd class="mono">{{ parentVersionId(selectedVersion) || '—' }}</dd></div>
                  <div><dt>派生资产</dt><dd class="mono">{{ selectedVersionAssetId || '—' }}</dd></div>
                  <div><dt>资产 SHA-256</dt><dd class="mono">{{ selectedVersionAsset?.sha256 ?? selectedVersionAsset?.content_sha256 ?? '—' }}</dd></div>
                </dl>
                <AssetImage v-if="selectedVersionAssetId" class="version-preview" :asset-id="selectedVersionAssetId" alt="所选版本的派生花砖图像" />
                <div><h3 class="subsection-title">操作链</h3><ol v-if="versionOperations.length" class="operation-list"><li v-for="(operation, index) in versionOperations" :key="index"><span>{{ operationLabel(operation) }}</span><code>{{ operation.type }}</code></li></ol><p v-else class="muted">该版本未返回操作记录。</p></div>
              </div>
            </div>
          </div>
        </section>

        <section class="panel history-panel">
          <div class="panel-header"><div><h2>Attempt 历史</h2><p>保留父子关系；点击查看完整 Top-K、质量与模型快照。</p></div><span class="tag">{{ attemptsTotal }} 次</span></div>
          <div class="panel-body">
            <ErrorNotice v-if="attemptsError" :error="attemptsError" title="Attempt 历史读取失败" compact retryable @retry="load" />
            <EmptyState v-else-if="!attempts.length" title="未返回 attempt" description="当前任务没有由 attempts API 返回的识别历史。" />
            <div v-else class="attempt-list">
              <button v-for="(item, index) in attempts" :key="attemptId(item) || index" class="attempt-row" :class="{ 'attempt-selected': attemptId(item) === selectedAttemptId }" type="button" :disabled="!attemptId(item) || attemptBusy" @click="loadAttempt(attemptId(item))">
                <span class="attempt-sequence mono">#{{ item.sequence_no ?? '—' }}</span>
                <span class="attempt-copy"><strong class="mono">{{ shortId(attemptId(item)) }}</strong><small>父 attempt：{{ item.parent_attempt_id ?? item.parent_id ?? '—' }}</small><small>{{ item.model_version ?? item.model?.model_version ?? item.model_snapshot?.model_version ?? '模型版本未提供' }} · {{ formatDate(item.created_at) }}</small></span>
                <StatusBadge :status="item.status" />
              </button>
            </div>
            <p v-if="attemptsTotal > attempts.length" class="field-hint">当前显示 {{ attempts.length }} / {{ attemptsTotal }} 次由本页 API 返回的 attempt。</p>
          </div>
        </section>
      </div>

      <section class="panel">
        <div class="panel-header"><div><h2>识别候选与证据</h2><p>候选、质量与模型均来自所选 attempt 的完整详情响应。</p></div><span v-if="selectedAttemptId" class="tag mono">{{ selectedAttemptId }}</span></div>
        <div class="panel-body">
          <EmptyState v-if="!selectedAttemptId" icon="search" title="请选择 attempt" description="从 Attempt 历史中选择一条记录以读取完整识别证据。" />
          <LoadingState v-else-if="attemptBusy" label="正在读取完整候选、质量与模型快照" />
          <ErrorNotice v-else-if="attemptError" :error="attemptError" title="Attempt 详情读取失败" retryable @retry="loadAttempt(selectedAttemptId)" />
          <CandidatePanel v-else-if="attemptDetail" :candidates="candidatesFrom(attemptDetail)" :quality="qualityFrom(attemptDetail)" :model="modelFrom(attemptDetail)" :warnings="attemptWarnings" :decision="matchDecisionDetail" />
        </div>
      </section>

      <section v-if="status === 'COMPLETED'" class="panel">
        <div class="panel-header"><div><h2>样本回流</h2><p>仅展示任务详情实际返回的样本 ID 或不可回流原因。</p></div></div>
        <div class="panel-body">
          <EmptyState v-if="!hasFeedback" icon="samples" title="未返回样本回流信息" description="当前任务详情没有可展示的回流样本或原因，页面不会补造记录。" />
          <div v-else class="stack">
            <dl class="definition-list">
              <div><dt>回流样本 ID</dt><dd class="mono">{{ feedbackSampleId || '—' }}</dd></div>
              <div><dt>不可回流 / 资格原因</dt><dd>{{ feedbackReason || '—' }}</dd></div>
              <div><dt>训练资格</dt><dd>{{ feedback?.training_eligible === true ? '可训练' : feedback?.training_eligible === false ? '不可训练' : '—' }}</dd></div>
              <div><dt>来源任务</dt><dd class="mono">{{ feedback?.source_task_id ?? '—' }}</dd></div>
              <div><dt>来源 Attempt</dt><dd class="mono">{{ feedback?.source_attempt_id ?? '—' }}</dd></div>
              <div><dt>来源资产版本</dt><dd class="mono">{{ feedback?.source_asset_version_id ?? '—' }}</dd></div>
            </dl>
            <details v-if="feedback"><summary class="feedback-summary">查看服务端回流字段</summary><pre class="code-block">{{ JSON.stringify(feedback, null, 2) }}</pre></details>
          </div>
        </div>
      </section>
    </template>

    <BaseModal :open="assignOpen" :title="assigneeId ? '重分派 reviewer' : '分派 reviewer'" description="候选人通过 GET /users?role=reviewer 真实读取；服务端仍会校验 admin 权限。" :busy="actionBusy === 'assign'" @close="closeAssign">
      <div class="stack">
        <ErrorNotice :error="reviewerError" title="Reviewer 列表读取失败" compact retryable @retry="loadReviewers" />
        <ErrorNotice :error="actionError" title="分派未完成" compact />
        <LoadingState v-if="reviewerBusy" label="正在读取 reviewer 候选人" />
        <EmptyState v-else-if="!reviewerError && !reviewers.length" icon="users" title="没有可用 reviewer" description="用户 API 未返回角色为 reviewer 且未停用的候选人。" />
        <div v-else-if="reviewers.length" class="field"><label for="reviewer-select">Reviewer</label><select id="reviewer-select" v-model="selectedReviewerId" class="select" required :disabled="actionBusy === 'assign'"><option value="" disabled>请选择 reviewer</option><option v-for="reviewer in reviewers" :key="reviewerId(reviewer)" :value="reviewerId(reviewer)">{{ reviewer.display_name ?? reviewer.username }} · @{{ reviewer.username }}</option></select><p class="field-hint">当前锁版本：v{{ lockVersion }}。保存时发送 reviewer_id 与 expected_lock_version。</p></div>
      </div>
      <template #footer><button class="button button-secondary" type="button" :disabled="actionBusy === 'assign'" @click="closeAssign">取消</button><button class="button button-primary" type="button" :disabled="actionBusy === 'assign' || reviewerBusy || !selectedReviewerId" @click="submitAssign"><span v-if="actionBusy === 'assign'" class="spinner" />确认分派</button></template>
    </BaseModal>

    <BaseModal :open="Boolean(pendingAction)" :title="actionCopy[pendingAction]?.title ?? '任务操作'" :description="actionCopy[pendingAction]?.description" :busy="Boolean(actionBusy)" @close="closeAction">
      <ErrorNotice :error="actionError" title="操作未完成" compact />
      <div class="notice notice-warning"><AppIcon name="warning" :size="18" /><p>任务 {{ shortId(taskId) }} 当前状态为 {{ status }}，将使用 expected_lock_version={{ lockVersion }}。状态与锁版本可能已被其他操作改变。</p></div>
      <template #footer><button class="button button-secondary" type="button" :disabled="Boolean(actionBusy)" @click="closeAction">返回</button><button class="button" :class="pendingAction === 'cancel' ? 'button-danger' : 'button-primary'" type="button" :disabled="Boolean(actionBusy)" @click="runAction"><span v-if="actionBusy" class="spinner" />确认{{ actionCopy[pendingAction]?.title }}</button></template>
    </BaseModal>

    <ExportDialog :open="exportOpen" :task-ids="[taskId]" @close="exportOpen = false" />
  </div>
</template>

<style scoped>
.task-detail-view { min-width: 0; }
.task-detail-view :deep(.page-header) { margin-bottom: 6px; }
.summary-body { display: flex; flex-direction: column; gap: 24px; }
.summary-heading { display: flex; align-items: flex-start; justify-content: space-between; gap: 18px; }
.summary-heading h2 { margin: 0 0 7px; font-size: 21px; overflow-wrap: anywhere; }
.summary-heading p { margin: 0; color: var(--muted); font-size: 10px; overflow-wrap: anywhere; }
.summary-grid { grid-template-columns: repeat(4, minmax(0, 1fr)); }
.hash-value { font-size: 9px !important; }
.action-buttons { display: flex; flex-wrap: wrap; gap: 10px; }
.asset-header { align-items: center; }
.asset-compare { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 16px; }
.asset-compare.asset-single { grid-template-columns: minmax(0, 1fr); }
.asset-detail-card { min-width: 0; overflow: hidden; border: 1px solid var(--line); border-radius: 10px; background: #0a0f18; }
.asset-card-heading { display: flex; align-items: center; justify-content: space-between; gap: 12px; padding: 12px 14px; border-bottom: 1px solid var(--line-soft); }
.asset-card-heading strong { font-size: 12px; }
.asset-detail-card :deep(.asset-image) { min-height: 330px; border-radius: 0; }
.asset-detail-card dl { display: grid; gap: 11px; margin: 0; padding: 14px; }
.asset-detail-card dt { margin-bottom: 4px; color: var(--muted); font-size: 9px; }
.asset-detail-card dd { margin: 0; color: var(--text-soft); font-size: 10px; line-height: 1.55; overflow-wrap: anywhere; }
.reference-card { margin: 0 22px 22px; overflow: hidden; border: 1px solid var(--line); border-radius: 10px; background: var(--bg-raised); }
.reference-card-header { display: flex; align-items: center; justify-content: space-between; gap: 12px; padding: 10px 14px; border-bottom: 1px solid var(--line-soft); }
.reference-card-header .eyebrow { margin: 0; }
.reference-card-body { display: grid; grid-template-columns: minmax(0, 220px) minmax(0, 1fr); gap: 1px; background: var(--line-soft); }
.reference-thumb { position: relative; display: flex; align-items: center; justify-content: center; height: 190px; overflow: hidden; background: #0a0f18; }
.reference-thumb a { display: flex; width: 100%; height: 100%; align-items: center; justify-content: center; }
.reference-thumb img { width: 100%; height: 100%; object-fit: contain; opacity: 0; transition: opacity 160ms; }
.reference-thumb img.is-ready { opacity: 1; }
.reference-thumb-state { position: absolute; inset: 0; display: flex; flex-direction: column; align-items: center; justify-content: center; gap: 8px; padding: 12px; color: var(--muted); background: #0a0f18; font-size: 10px; text-align: center; }
.reference-thumb-state svg { color: var(--clay); }
.reference-thumb-state small { max-width: 180px; color: #526079; font-size: 9px; line-height: 1.5; }
.reference-info { display: flex; min-width: 0; flex-direction: column; gap: 10px; padding: 14px; background: #0a0f18; }
.reference-title { display: flex; min-width: 0; align-items: baseline; gap: 10px; }
.reference-title strong { color: var(--indigo); font-size: 11px; }
.reference-title span { overflow: hidden; color: var(--text); font-size: 12px; text-overflow: ellipsis; white-space: nowrap; }
.reference-meta { display: grid; grid-template-columns: repeat(auto-fit, minmax(140px, 1fr)); gap: 8px 14px; margin: 0; }
.reference-meta dt { margin-bottom: 3px; color: var(--muted); font-size: 9px; }
.reference-meta dd { margin: 0; color: var(--text-soft); font-size: 10px; overflow-wrap: anywhere; }
.reference-note { margin: 0; color: var(--clay); font-size: 9px; }
.reference-link { display: inline-flex; width: fit-content; align-items: center; gap: 6px; color: var(--indigo); font-size: 10px; text-decoration: none; }
.reference-link:hover { text-decoration: underline; }
.history-layout { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 18px; align-items: start; }
.history-panel { min-width: 0; }
.version-list, .attempt-list { display: flex; max-height: 410px; flex-direction: column; gap: 7px; overflow-y: auto; }
.version-node, .attempt-row { display: flex; width: 100%; min-width: 0; align-items: center; gap: 10px; padding: 11px 12px; color: var(--text-soft); border: 1px solid var(--line-soft); border-radius: 8px; background: rgba(8, 13, 21, .6); cursor: pointer; text-align: left; transition: border-color 150ms, background 150ms; }
.version-node:hover:not(:disabled), .attempt-row:hover:not(:disabled) { border-color: var(--line-bright); background: var(--panel-hover); }
.version-node:disabled, .attempt-row:disabled { cursor: wait; }
.version-selected, .attempt-selected { border-color: var(--indigo-strong); background: var(--indigo-dim); }
.version-current { box-shadow: inset 2px 0 0 var(--green); }
.tree-mark { flex: 0 0 auto; color: var(--indigo); font-family: Consolas, monospace; }
.version-copy, .attempt-copy { display: flex; min-width: 0; flex: 1; flex-direction: column; gap: 4px; }
.version-copy strong, .attempt-copy strong { color: var(--text); font-size: 11px; }
.version-copy small, .attempt-copy small { color: var(--muted); font-size: 9px; line-height: 1.45; overflow-wrap: anywhere; }
.version-node > .tag { flex: 0 0 auto; }
.attempt-sequence { flex: 0 0 auto; color: var(--indigo); font-size: 12px; }
.attempt-row :deep(.status-badge) { flex: 0 0 auto; }
.history-panel .field-hint { margin-top: 12px; }
.version-detail { margin-top: 18px; padding-top: 18px; border-top: 1px solid var(--line); }
.compact-definitions { gap: 12px; }
.version-preview { min-height: 240px; }
.subsection-title { margin: 0 0 10px; font-size: 12px; }
.operation-list { display: flex; flex-direction: column; gap: 7px; margin: 0; padding-left: 22px; color: var(--text-soft); font-size: 11px; }
.operation-list li { padding-left: 4px; }
.operation-list code { margin-left: 8px; color: var(--muted); }
.feedback-summary { margin-bottom: 12px; color: var(--text-soft); cursor: pointer; font-size: 12px; }
@media (max-width: 1250px) { .summary-grid { grid-template-columns: repeat(2, minmax(0, 1fr)); } .history-layout { grid-template-columns: 1fr; } }
@media (max-width: 820px) { .asset-header { align-items: flex-start; flex-direction: column; } .asset-compare { grid-template-columns: 1fr; } .asset-detail-card :deep(.asset-image) { min-height: 260px; } .reference-card-body { grid-template-columns: minmax(0, 1fr); } .reference-thumb { height: 220px; } }
@media (max-width: 560px) { .summary-heading { flex-direction: column; } .summary-grid { grid-template-columns: 1fr; } .action-buttons .button { width: 100%; } .asset-header .tabs { width: 100%; } .asset-header .tab { flex: 1; } .attempt-row { align-items: flex-start; flex-wrap: wrap; } }
</style>