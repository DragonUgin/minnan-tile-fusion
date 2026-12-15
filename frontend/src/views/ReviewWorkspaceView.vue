<script setup>
import { computed, onMounted, ref, watch } from 'vue'
import { useRoute } from 'vue-router'
import { patternsApi, reviewApi, tasksApi } from '../api/resources.js'
import { useUiStore } from '../stores/ui.js'
import { useAuthStore } from '../stores/auth.js'
import { assetIdOf, attemptFrom, candidatesFrom, currentAssetFrom, currentVersionFrom, modelFrom, originalAssetFrom, qualityFrom, taskFrom, topReferenceFrom } from '../utils/review.js'
import { createRequestId } from '../api/client.js'
import { formatDate, formatNumber, listOf, shortId } from '../utils/format.js'
import PageHeader from '../components/PageHeader.vue'
import ErrorNotice from '../components/ErrorNotice.vue'
import LoadingState from '../components/LoadingState.vue'
import StatusBadge from '../components/StatusBadge.vue'
import AssetImage from '../components/AssetImage.vue'
import CandidatePanel from '../components/CandidatePanel.vue'
import AppIcon from '../components/AppIcon.vue'
import ReviewEditor from '../editor/ReviewEditor.vue'

const route = useRoute()
const ui = useUiStore()
const auth = useAuthStore()
const taskId = computed(() => route.params.taskId)
const loading = ref(true)
const error = ref(null)
const workPackage = ref({})
const task = ref({})
const versions = ref([])
const attempts = ref([])
const selectedVersionId = ref('')
const selectedAttempt = ref(null)
const activePanel = ref('candidates')
const compareMode = ref('side')
const patterns = ref([])
const patternError = ref(null)
const selectedPatternId = ref('')
const customPatternId = ref('')
const outcome = ref('confirmed')
const comment = ref('')
const actionBusy = ref('')
const actionError = ref(null)
const confirmationResult = ref(null)
const reidentifyResult = ref(null)

const selectedVersion = computed(() => versions.value.find(item => versionId(item) === selectedVersionId.value) ?? (versionId(currentVersionFrom(workPackage.value)) === selectedVersionId.value ? currentVersionFrom(workPackage.value) : null))
const originalAssetId = computed(() => assetIdOf(originalAssetFrom(workPackage.value)))
const processedAssetId = computed(() => assetIdOf(selectedVersion.value?.asset ?? selectedVersion.value) ?? assetIdOf(currentAssetFrom(workPackage.value)))
const baseAttempt = computed(() => selectedAttempt.value ?? attemptFrom(workPackage.value))
const baseAttemptId = computed(() => attemptId(baseAttempt.value))
const displayCandidates = computed(() => selectedAttempt.value ? candidatesFrom(selectedAttempt.value) : candidatesFrom(workPackage.value))
const displayDecision = computed(() => selectedAttempt.value?.match_decision_detail ?? workPackage.value?.match_decision_detail ?? attemptFrom(workPackage.value)?.match_decision_detail ?? {})
const topReference = computed(() => topReferenceFrom(displayCandidates.value, displayDecision.value))
const referenceImageFailed = ref(false)
const referenceImageLoaded = ref(false)
watch(() => topReference.value?.imageUrl, () => {
  referenceImageFailed.value = false
  referenceImageLoaded.value = false
})
function onReferenceImageLoad() { referenceImageLoaded.value = true }
function onReferenceImageError() { referenceImageFailed.value = true; referenceImageLoaded.value = false }
const displayModel = computed(() => selectedAttempt.value?.model ?? selectedAttempt.value?.model_snapshot ?? modelFrom(workPackage.value))
const displayQuality = computed(() => selectedAttempt.value?.quality ?? selectedAttempt.value?.evidence?.quality ?? qualityFrom(workPackage.value))
const displayWarnings = computed(() => selectedAttempt.value?.warnings ?? workPackage.value?.warnings ?? baseAttempt.value?.warnings ?? [])
const canAct = computed(() => ['REVIEWING', 'REVIEW_QUEUED'].includes(task.value.status))
const canReidentify = computed(() => canAct.value || (auth.isAdmin && task.value.status === 'COMPLETED'))
const finalPatternId = computed(() => customPatternId.value || selectedPatternId.value)

function versionId(version) {
  return version?.version_id ?? version?.asset_version_id ?? version?.id ?? ''
}

function attemptId(attempt) {
  return attempt?.attempt_id ?? attempt?.id ?? ''
}

async function load(focusVersionId = '') {
  loading.value = true
  error.value = null
  confirmationResult.value = null
  try {
    const [packageResponse, versionsResponse, attemptsResponse] = await Promise.all([
      reviewApi.workPackage(taskId.value),
      tasksApi.versions(taskId.value, { page: 1, page_size: 100 }),
      tasksApi.attempts(taskId.value, { page: 1, page_size: 100 })
    ])
    workPackage.value = packageResponse.data ?? {}
    task.value = taskFrom(packageResponse.data)
    const versionList = listOf(versionsResponse.data)
    const current = currentVersionFrom(packageResponse.data)
    versions.value = versionList.items.length ? versionList.items : (current ? [current] : [])
    attempts.value = listOf(attemptsResponse.data).items
    selectedVersionId.value = focusVersionId || versionId(current) || task.value.current_version_id || versionId(versions.value[0]) || ''
    selectedAttempt.value = null
    selectedPatternId.value = ''
    customPatternId.value = ''
    reidentifyResult.value = null
    await loadPatterns()
  } catch (reason) {
    error.value = reason
  } finally {
    loading.value = false
  }
}

async function loadPatterns() {
  patternError.value = null
  try {
    const response = await patternsApi.list({ page: 1, page_size: 100, status: 'active' })
    patterns.value = listOf(response.data).items
  } catch (reason) {
    patternError.value = reason
    patterns.value = []
  }
}

async function selectAttempt(attempt) {
  const id = attemptId(attempt)
  if (!id || id === baseAttemptId.value && selectedAttempt.value) return
  actionBusy.value = `attempt-${id}`
  actionError.value = null
  try {
    const response = await tasksApi.attempt(taskId.value, id)
    selectedAttempt.value = response.data?.attempt ?? response.data
    activePanel.value = 'candidates'
    selectedPatternId.value = ''
  } catch (reason) {
    actionError.value = reason
  } finally {
    actionBusy.value = ''
  }
}

function selectVersion(version) {
  selectedVersionId.value = versionId(version)
  selectedPatternId.value = ''
  confirmationResult.value = null
}

function selectCandidate(candidate) {
  selectedPatternId.value = candidate.pattern_id
  customPatternId.value = ''
  outcome.value = 'confirmed'
}

async function startReview() {
  actionBusy.value = 'start'
  actionError.value = null
  try {
    await reviewApi.start(taskId.value, { expected_lock_version: task.value.lock_version })
    await load(selectedVersionId.value)
  } catch (reason) {
    actionError.value = reason
    if (reason.status === 409) await load(selectedVersionId.value)
  } finally {
    actionBusy.value = ''
  }
}

async function releaseReview() {
  actionBusy.value = 'release'
  actionError.value = null
  try {
    const response = await tasksApi.release(taskId.value, { expected_lock_version: task.value.lock_version })
    ui.notify('复核任务已释放', 'success', `request_id: ${response.requestId}`)
    await load(selectedVersionId.value)
  } catch (reason) {
    actionError.value = reason
  } finally {
    actionBusy.value = ''
  }
}

async function reidentify() {
  if (!selectedVersionId.value || !baseAttemptId.value) {
    actionError.value = new Error('必须选择已持久化版本和父 attempt 后才能重识别')
    return
  }
  actionBusy.value = 'reidentify'
  actionError.value = null
  const idempotency = createRequestId()
  try {
    const response = await tasksApi.reidentify(taskId.value, {
      asset_version_id: selectedVersionId.value,
      parent_attempt_id: baseAttemptId.value,
      expected_lock_version: task.value.lock_version
    }, idempotency)
    reidentifyResult.value = response.data
    ui.notify('已创建关联的新 attempt，未覆盖历史候选', 'success', `HTTP ${response.status} · request_id: ${response.requestId}`)
    await load(selectedVersionId.value)
    reidentifyResult.value = response.data
  } catch (reason) {
    actionError.value = reason
    if (reason.status === 409) await load(selectedVersionId.value)
  } finally {
    actionBusy.value = ''
  }
}

async function confirm() {
  actionError.value = null
  if (outcome.value === 'confirmed' && !finalPatternId.value) {
    actionError.value = new Error('最终确认前请选择 Top-K 候选或通过改类选择图案')
    return
  }
  if (outcome.value === 'unable_to_determine' && !comment.value.trim()) {
    actionError.value = new Error('标记无法确定时必须填写原因')
    return
  }
  if (!selectedVersionId.value || !baseAttemptId.value) {
    actionError.value = new Error('缺少来源 attempt 或资产版本，不能确认')
    return
  }
  actionBusy.value = 'confirm'
  const idempotency = createRequestId()
  try {
    const response = await tasksApi.confirm(taskId.value, {
      parent_attempt_id: baseAttemptId.value,
      asset_version_id: selectedVersionId.value,
      expected_lock_version: task.value.lock_version,
      outcome: outcome.value,
      pattern_id: outcome.value === 'confirmed' ? finalPatternId.value : null,
      reason: comment.value.trim(),
      add_to_sample: true
    }, idempotency)
    confirmationResult.value = response.data
    ui.notify('人工结论已确认，任务已完成', 'success', `request_id: ${response.requestId}`)
    await load(selectedVersionId.value)
    confirmationResult.value = response.data
  } catch (reason) {
    actionError.value = reason
    if (reason.status === 409) await load(selectedVersionId.value)
  } finally {
    actionBusy.value = ''
  }
}

watch(taskId, () => load())
onMounted(() => load())
</script>

<template>
  <div class="stack review-workspace">
    <PageHeader eyebrow="HUMAN VERIFICATION DESK" title="复核工作台" description="核对原图、处理版本与识别依据后给出人工结论。">
      <template #actions><StatusBadge :status="task.status" /><RouterLink class="button button-secondary" :to="{ name: 'task-detail', params: { taskId } }">任务详情</RouterLink><button class="button button-secondary" type="button" :disabled="loading" @click="load(selectedVersionId)"><AppIcon name="refresh" :size="16" />刷新工作包</button></template>
    </PageHeader>
    <ErrorNotice v-if="error" :error="error" title="复核工作包未能载入" retryable @retry="load(selectedVersionId)" />
    <LoadingState v-if="loading" label="正在读取授权原图、版本、候选与识别依据" />
    <template v-else-if="!error">
      <div class="review-context panel"><div><span>任务</span><strong class="mono">{{ taskId }}</strong></div><div><span>当前锁版本</span><strong class="mono">{{ task.lock_version ?? '—' }}</strong></div><div><span>来源 attempt</span><strong class="mono">{{ baseAttemptId || '—' }}</strong></div><div><span>复核员</span><strong>{{ task.assignee?.display_name ?? task.assignee_name ?? task.reviewer?.display_name ?? '按服务端工作包授权' }}</strong></div><div class="button-row"><button v-if="task.status === 'REVIEW_QUEUED'" class="button button-primary button-small" type="button" :disabled="Boolean(actionBusy)" @click="startReview"><AppIcon name="play" :size="14" />开始复核</button><button v-if="task.status === 'REVIEWING'" class="button button-secondary button-small" type="button" :disabled="Boolean(actionBusy)" @click="releaseReview">释放任务</button></div></div>
      <ErrorNotice v-if="actionError" :error="actionError" title="复核动作未完成" compact />
      <section class="panel image-evidence">
        <div class="panel-header"><div><div class="panel-title"><AppIcon name="eye" :size="18" /><h2>图像证据</h2></div><p>原图不可修改；处理图来自所选持久化版本</p></div><div class="tabs"><button class="tab" :class="{ 'tab-active': compareMode === 'side' }" type="button" @click="compareMode = 'side'">并列</button><button class="tab" :class="{ 'tab-active': compareMode === 'original' }" type="button" @click="compareMode = 'original'">原图</button><button class="tab" :class="{ 'tab-active': compareMode === 'processed' }" type="button" @click="compareMode = 'processed'">处理图</button></div></div>
        <div class="image-comparison" :class="`compare-${compareMode}`"><div v-if="compareMode !== 'processed'" class="evidence-image"><div class="evidence-label"><span>ORIGINAL / 原始资产</span><code>{{ originalAssetId || '—' }}</code></div><AssetImage :asset-id="originalAssetId" alt="任务原始花砖图像" /></div><div v-if="compareMode !== 'original'" class="evidence-image"><div class="evidence-label"><span>DERIVED / {{ shortId(selectedVersionId) }}</span><code>{{ processedAssetId || '—' }}</code></div><AssetImage :asset-id="processedAssetId" alt="所选版本的处理花砖图像" /></div></div>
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
                <div><dt>地点</dt><dd>{{ topReference.siteName || '未标注地点' }}</dd></div>
                <div><dt>文件名</dt><dd>{{ topReference.originalFilename || '—' }}</dd></div>
                <div><dt>Top-1 距离</dt><dd class="mono">{{ formatNumber(topReference.distance) }}</dd></div>
                <div v-if="topReference.sampleDistance != null"><dt>样本级距离</dt><dd class="mono">{{ formatNumber(topReference.sampleDistance) }}<small v-if="topReference.isExactMatch"> · 同图命中</small></dd></div>
              </dl>
              <p class="reference-note">距离，非概率；需人工确认。</p>
              <a class="reference-link" :href="topReference.imageUrl" target="_blank" rel="noopener">打开参考图<AppIcon name="arrow" :size="14" /></a>
            </div>
          </div>
        </div>
      </section>
      <ReviewEditor :task-id="taskId" :task="task" :work-package="workPackage" :versions="versions" :selected-version="selectedVersion" :parent-busy="Boolean(actionBusy)" @updated="load" @select-version="selectVersion" />
      <div class="review-decision-grid">
        <section class="panel candidate-section">
          <div class="panel-header"><div class="tabs"><button class="tab" :class="{ 'tab-active': activePanel === 'candidates' }" type="button" @click="activePanel = 'candidates'">候选与质量依据</button><button class="tab" :class="{ 'tab-active': activePanel === 'attempts' }" type="button" @click="activePanel = 'attempts'">Attempt 历史 · {{ attempts.length }}</button></div><span class="tag">非概率建议</span></div>
          <div class="panel-body">
            <CandidatePanel v-if="activePanel === 'candidates'" :candidates="displayCandidates" :model="displayModel" :quality="displayQuality" :warnings="displayWarnings" :decision="displayDecision" :selectable="canAct" :selected-id="selectedPatternId" @select="selectCandidate" />
            <div v-else class="attempt-list"><button v-for="attempt in attempts" :key="attemptId(attempt)" class="attempt-item" :class="{ 'attempt-active': baseAttemptId === attemptId(attempt) }" type="button" :disabled="Boolean(actionBusy)" @click="selectAttempt(attempt)"><span class="attempt-sequence">#{{ attempt.sequence_no ?? '—' }}</span><span><strong>{{ attempt.trigger_type ?? attempt.status ?? 'attempt' }}</strong><small>{{ formatDate(attempt.created_at) }} · {{ attempt.status ?? '—' }}</small><code>parent: {{ attempt.parent_attempt_id ?? 'root' }}</code></span><StatusBadge :status="attempt.status" /></button><div v-if="!attempts.length" class="operation-empty">工作包未返回 attempt 历史。</div></div>
          </div>
        </section>
        <aside class="panel decision-panel">
          <div class="panel-header"><div><div class="panel-title"><AppIcon name="review" :size="18" /><h2>人工结论与重识别</h2></div><p>固定来源 attempt + 已保存资产版本 + 锁版本</p></div></div>
          <div class="panel-body stack">
            <div class="notice"><AppIcon name="info" :size="16" /><p>重识别输入：{{ shortId(selectedVersionId) }}；未保存预览不可用，结果会新建 attempt。</p></div>
            <button class="button button-secondary reidentify-button" type="button" :disabled="Boolean(actionBusy) || !canReidentify || !selectedVersionId || !baseAttemptId" @click="reidentify"><AppIcon name="retry" :size="16" />{{ actionBusy === 'reidentify' ? '正在创建…' : '对此版本显式重识别' }}</button>
            <div v-if="reidentifyResult" class="result-box"><span>新 attempt</span><strong class="mono">{{ reidentifyResult.attempt_id ?? '—' }}</strong><small>sequence_no: {{ reidentifyResult.sequence_no ?? '—' }} · {{ reidentifyResult.status ?? task.status }}</small></div>
            <div class="decision-divider" />
            <div class="field"><label for="pattern-override">改类 / 从图案档案选择</label><select id="pattern-override" v-model="customPatternId" class="select" :disabled="!canAct" @change="selectedPatternId = ''; outcome = 'confirmed'"><option value="">使用已选 Top-K 候选</option><option v-for="pattern in patterns" :key="pattern.pattern_id ?? pattern.id" :value="pattern.pattern_id ?? pattern.id">{{ pattern.code }} · {{ pattern.name }}</option></select></div>
            <ErrorNotice v-if="patternError" :error="patternError" title="图案档案未能载入，仍可使用候选改类" compact retryable @retry="loadPatterns" />
            <div class="outcome-switch"><button type="button" :class="{ active: outcome === 'confirmed' }" :disabled="!canAct" @click="outcome = 'confirmed'">确认类别</button><button type="button" :class="{ active: outcome === 'unable_to_determine' }" :disabled="!canAct" @click="outcome = 'unable_to_determine'">无法确定</button></div>
            <div class="selected-outcome"><span>最终类别</span><strong v-if="outcome === 'unable_to_determine'">无法确定 · 不作为正式训练正样本</strong><strong v-else-if="finalPatternId" class="mono">{{ finalPatternId }}</strong><strong v-else class="text-clay">尚未选择类别</strong></div>
            <div class="field"><label for="review-comment">{{ outcome === 'unable_to_determine' ? '无法确定原因（必填）' : '复核说明' }}</label><textarea id="review-comment" v-model="comment" class="textarea" :disabled="!canAct" :required="outcome === 'unable_to_determine'" :placeholder="outcome === 'unable_to_determine' ? '说明候选不足、图像质量或多标签歧义等原因' : '记录人工核对依据或改类原因'" /></div>
            <div class="notice notice-warning"><AppIcon name="samples" :size="16" /><p>确认主标签后可建立回流样本；无法确定不作为训练正样本。</p></div>
            <button class="button button-primary confirm-button" type="button" :disabled="Boolean(actionBusy) || !canAct" @click="confirm"><AppIcon name="check" :size="17" />{{ actionBusy === 'confirm' ? '正在提交…' : outcome === 'confirmed' ? '最终人工确认' : '确认无法确定' }}</button>
            <div v-if="confirmationResult" class="result-box confirmation-result"><span>人工确认结果 · {{ confirmationResult.status ?? 'COMPLETED' }}</span><strong>{{ confirmationResult.final_pattern?.name ?? confirmationResult.final_pattern_id ?? (outcome === 'unable_to_determine' ? '无法确定' : '已确认') }}</strong><small v-if="confirmationResult.sample_id ?? confirmationResult.reflow_sample_id">回流样本：{{ confirmationResult.sample_id ?? confirmationResult.reflow_sample_id }}</small><small v-else>{{ confirmationResult.sample_reuse_reason ?? confirmationResult.reflow_reason ?? '服务端未返回可回流样本 ID，请查看任务详情中的实际结论。' }}</small></div>
          </div>
        </aside>
      </div>
    </template>
  </div>
</template>

<style scoped>
.review-context { display: grid; grid-template-columns: 1.5fr .6fr 1.2fr 1fr auto; align-items: center; gap: 18px; padding: 13px 17px; }
.review-context > div:not(.button-row) { display: flex; min-width: 0; flex-direction: column; gap: 4px; }
.review-context span { color: var(--muted); font-size: 8px; }
.review-context strong { overflow: hidden; font-size: 10px; text-overflow: ellipsis; white-space: nowrap; }
.image-comparison { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 1px; background: var(--line); }
.image-comparison.compare-original,
.image-comparison.compare-processed { grid-template-columns: 1fr; }
.evidence-image { min-width: 0; padding: 14px; background: var(--bg-raised); }
.evidence-label { display: flex; align-items: center; justify-content: space-between; gap: 12px; margin-bottom: 10px; color: var(--muted); font-size: 8px; letter-spacing: .07em; }
.evidence-label code { overflow: hidden; color: #526079; font-size: 8px; text-overflow: ellipsis; white-space: nowrap; }
.evidence-image .asset-image { height: 360px; }
.reference-card { margin: 0 14px 14px; overflow: hidden; border: 1px solid var(--line); border-radius: 10px; background: var(--bg-raised); }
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
.review-decision-grid { display: grid; grid-template-columns: minmax(0, 1.4fr) minmax(330px, .6fr); align-items: start; gap: 18px; }
.candidate-section { min-width: 0; }
.decision-panel { position: sticky; top: 18px; }
.reidentify-button,
.confirm-button { width: 100%; }
.decision-divider { height: 1px; background: var(--line); }
.outcome-switch { display: grid; grid-template-columns: 1fr 1fr; gap: 4px; padding: 4px; border: 1px solid var(--line); border-radius: 8px; background: #090e16; }
.outcome-switch button { min-height: 40px; color: var(--muted); border: 0; border-radius: 5px; background: transparent; cursor: pointer; font-size: 11px; }
.outcome-switch button.active { color: var(--text); background: var(--panel-strong); box-shadow: inset 0 0 0 1px var(--line-bright); }
.selected-outcome { display: flex; flex-direction: column; gap: 6px; padding: 11px; border: 1px solid var(--line); border-radius: 7px; }
.selected-outcome span { color: var(--muted); font-size: 9px; }
.selected-outcome strong { font-size: 10px; overflow-wrap: anywhere; }
.result-box { display: flex; flex-direction: column; gap: 6px; padding: 12px; border: 1px solid rgba(130, 144, 255, .25); border-radius: 8px; background: var(--indigo-dim); }
.result-box span { color: var(--muted); font-size: 9px; }
.result-box strong { font-size: 10px; overflow-wrap: anywhere; }
.result-box small { color: var(--text-soft); font-size: 9px; line-height: 1.5; }
.confirmation-result { border-color: rgba(111, 196, 160, .25); background: rgba(111, 196, 160, .05); }
.attempt-list { display: flex; flex-direction: column; gap: 8px; }
.attempt-item { display: flex; min-height: 68px; align-items: center; gap: 12px; padding: 12px; color: var(--text-soft); border: 1px solid var(--line); border-radius: 8px; background: #0a0f17; cursor: pointer; text-align: left; }
.attempt-active { border-color: var(--indigo-strong); background: var(--indigo-dim); }
.attempt-sequence { color: var(--indigo); font-family: Consolas, monospace; font-size: 16px; }
.attempt-item > span:nth-child(2) { display: flex; min-width: 0; flex: 1; flex-direction: column; gap: 4px; }
.attempt-item strong { font-size: 11px; }
.attempt-item small,
.attempt-item code { color: var(--muted); font-size: 9px; }
.operation-empty { padding: 24px; color: var(--muted); border: 1px dashed var(--line); border-radius: 8px; font-size: 11px; text-align: center; }
@media (max-width: 1280px) { .review-context { grid-template-columns: 1fr 1fr; } .review-context .button-row { grid-column: 1 / -1; } .review-decision-grid { grid-template-columns: 1fr; } .decision-panel { position: static; } }
@media (max-width: 700px) { .image-comparison { grid-template-columns: 1fr; } .evidence-image .asset-image { height: 300px; } .review-context { grid-template-columns: 1fr; } .review-context .button-row { grid-column: auto; } .reference-card-body { grid-template-columns: minmax(0, 1fr); } .reference-thumb { height: 220px; } }
</style>