<script setup>
import { computed, ref, watch } from 'vue'
import { download, saveBlob } from '../api/client.js'
import { exportsApi } from '../api/resources.js'
import { useAuthStore } from '../stores/auth.js'
import { useUiStore } from '../stores/ui.js'
import { forgetExport, readExportHistory, updateExportHistory } from '../utils/exportHistory.js'
import { formatBytes, formatDate, shortId } from '../utils/format.js'
import AppIcon from '../components/AppIcon.vue'
import BaseModal from '../components/BaseModal.vue'
import EmptyState from '../components/EmptyState.vue'
import ErrorNotice from '../components/ErrorNotice.vue'
import ExportDialog from '../components/ExportDialog.vue'
import PageHeader from '../components/PageHeader.vue'
import StatusBadge from '../components/StatusBadge.vue'

const auth = useAuthStore()
const ui = useUiStore()
const history = ref([])
const queried = ref(null)
const lookupId = ref('')
const lookupBusy = ref(false)
const lookupError = ref(null)
const taskIdsText = ref('')
const createError = ref('')
const createTaskIds = ref([])
const createOpen = ref(false)
const actionBusy = ref('')
const actionError = ref(null)
const actionTitle = ref('导出操作未完成')
const deleteTarget = ref(null)
let lookupSerial = 0

const includeLabels = {
  original_assets: '原始资产',
  derived_assets: '派生资产',
  attempts: '识别 attempts',
  review_actions: '人工复核动作'
}
const uuidPattern = /^[0-9a-f]{8}-[0-9a-f]{4}-[1-8][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/i
const ownerId = computed(() => auth.user?.user_id ?? auth.user?.id)
const records = computed(() => {
  const items = history.value.map(item => ({ ...item, _local: true }))
  const queriedId = exportId(queried.value)
  if (queriedId && !items.some(item => exportId(item) === queriedId)) items.unshift({ ...queried.value, export_id: queriedId, _local: false })
  return items
})

function exportId(value) {
  return value?.export_id ?? value?.id ?? ''
}

function exportData(payload) {
  return payload?.export ?? payload ?? {}
}

function validUuid(value) {
  return uuidPattern.test(String(value ?? '').trim())
}

function normalizedStatus(value) {
  return String(value ?? '').toUpperCase()
}

function downloadable(value) {
  return ['READY', 'SUCCEEDED', 'COMPLETED'].includes(normalizedStatus(value?.status))
}

function busyFor(kind, id) {
  return actionBusy.value === `${kind}:${id}`
}


function scopeTasks(value) {
  const items = value?.scope?.task_ids ?? value?.task_ids ?? []
  return Array.isArray(items) ? items : []
}

function includedParts(value) {
  const include = value?.include ?? {}
  return Object.entries(includeLabels).filter(([key]) => include[key]).map(([, label]) => label)
}

function loadHistory() {
  history.value = readExportHistory(ownerId.value)
}

function parseTaskIds() {
  const source = taskIdsText.value.trim()
  if (!source) throw new Error('请至少输入一个任务 UUID')
  let values
  if (source.startsWith('[')) {
    let parsed
    try { parsed = JSON.parse(source) } catch { throw new Error('任务 UUID JSON 数组格式无效') }
    if (!Array.isArray(parsed) || parsed.some(item => typeof item !== 'string')) throw new Error('JSON 内容必须是任务 UUID 字符串数组')
    values = parsed
  } else {
    values = source.split(/[\s,，;；]+/)
  }
  const items = [...new Set(values.map(item => item.trim()).filter(Boolean))]
  if (!items.length) throw new Error('请至少输入一个任务 UUID')
  const invalid = items.find(item => !validUuid(item))
  if (invalid) throw new Error(`无效任务 UUID：${invalid}`)
  return items
}

function openCreate() {
  createError.value = ''
  try {
    createTaskIds.value = parseTaskIds()
    createOpen.value = true
  } catch (error) {
    createError.value = error.message
    createTaskIds.value = []
  }
}

function handleCreated(data) {
  loadHistory()
  const id = exportId(data)
  if (id && exportId(queried.value) === id) queried.value = data
}

async function lookup() {
  const id = lookupId.value.trim()
  lookupError.value = null
  if (!validUuid(id)) {
    const error = new Error('请输入完整的导出 UUID')
    error.code = 'VALIDATION_ERROR'
    lookupError.value = error
    return
  }
  const serial = ++lookupSerial
  lookupBusy.value = true
  try {
    const response = await exportsApi.get(encodeURIComponent(id))
    if (serial !== lookupSerial) return
    const data = exportData(response.data)
    queried.value = { ...data, export_id: exportId(data) || id, request_id: response.requestId }
    if (history.value.some(item => exportId(item) === id)) updateExportHistory(ownerId.value, id, { ...data, request_id: response.requestId })
    loadHistory()
  } catch (error) {
    if (serial === lookupSerial) {
      queried.value = null
      lookupError.value = error
    }
  } finally {
    if (serial === lookupSerial) lookupBusy.value = false
  }
}

async function refresh(record) {
  const id = exportId(record)
  if (!id || actionBusy.value) return
  actionBusy.value = `refresh:${id}`
  actionError.value = null
  actionTitle.value = `导出 ${shortId(id)} 刷新失败`
  try {
    const response = await exportsApi.get(encodeURIComponent(id))
    const data = exportData(response.data)
    if (record._local) updateExportHistory(ownerId.value, id, { ...data, request_id: response.requestId })
    if (exportId(queried.value) === id) queried.value = { ...data, export_id: id, request_id: response.requestId }
    loadHistory()
    ui.notify('导出状态已刷新', 'success', `request_id: ${response.requestId}`)
  } catch (error) {
    actionError.value = error
  } finally {
    if (busyFor('refresh', id)) actionBusy.value = ''
  }
}

async function downloadRecord(record) {
  const id = exportId(record)
  if (!id || !downloadable(record) || actionBusy.value) return
  actionBusy.value = `download:${id}`
  actionError.value = null
  actionTitle.value = `导出 ${shortId(id)} 下载失败`
  try {
    const response = await download(`/exports/${encodeURIComponent(id)}/content`)
    const extension = String(record.format ?? 'zip').toLowerCase()
    saveBlob(response.blob, response.filename ?? `minnan-export-${id}.${extension}`)
    ui.notify('导出文件已开始下载', 'success', `request_id: ${response.requestId}`)
  } catch (error) {
    actionError.value = error
  } finally {
    if (busyFor('download', id)) actionBusy.value = ''
  }
}

function askDelete(record) {
  if (actionBusy.value) return
  actionError.value = null
  actionTitle.value = '导出删除失败'
  deleteTarget.value = record
}

function closeDelete() {
  if (actionBusy.value) return
  deleteTarget.value = null
  actionError.value = null
}

async function removeRecord() {
  const id = exportId(deleteTarget.value)
  if (!id || actionBusy.value) return
  actionBusy.value = `delete:${id}`
  actionError.value = null
  try {
    const response = await exportsApi.remove(encodeURIComponent(id))
    forgetExport(ownerId.value, id)
    if (exportId(queried.value) === id) queried.value = null
    loadHistory()
    deleteTarget.value = null
    ui.notify('导出已删除，本地索引已同步清理', 'success', `request_id: ${response.requestId}`)
  } catch (error) {
    actionError.value = error
  } finally {
    if (busyFor('delete', id)) actionBusy.value = ''
  }
}

watch(ownerId, () => {
  lookupSerial += 1
  queried.value = null
  lookupError.value = null
  actionError.value = null
  deleteTarget.value = null
  loadHistory()
}, { immediate: true })
</script>

<template>
  <div class="stack exports-view">
    <PageHeader eyebrow="AUTHORIZED EXPORTS" title="导出中心" description="创建 JSON、CSV 或 ZIP 导出，按 UUID 查询服务端状态，并下载仍在有效期内的授权结果。">
      <template #actions><button class="button button-secondary" type="button" :disabled="lookupBusy" @click="loadHistory"><AppIcon name="refresh" :size="16" />重读本地索引</button></template>
    </PageHeader>

    <div class="notice"><AppIcon name="info" :size="18" /><p><strong>本地索引不是服务端全量列表。</strong>下方仅自动列出此浏览器、当前账号通过本系统真实创建过的导出；其他导出可输入 UUID 查询，查询结果不会擅自写入本地创建索引。</p></div>

    <div class="export-forms">
      <section class="panel">
        <div class="panel-header"><div><h2>按 UUID 查询</h2><p>调用 GET /exports/{id}，权限与可见性由服务端决定。</p></div></div>
        <form class="panel-body inline-form" @submit.prevent="lookup">
          <div class="field"><label for="export-lookup">导出 UUID</label><input id="export-lookup" v-model="lookupId" class="input mono" placeholder="00000000-0000-4000-8000-000000000000" autocomplete="off" :disabled="lookupBusy" /></div>
          <button class="button button-primary" type="submit" :disabled="lookupBusy || !lookupId.trim()"><span v-if="lookupBusy" class="spinner" /><AppIcon v-else name="search" :size="16" />{{ lookupBusy ? '正在查询' : '查询导出' }}</button>
        </form>
        <ErrorNotice v-if="lookupError" class="panel-error" :error="lookupError" title="导出查询失败" compact retryable @retry="lookup" />
      </section>

      <section class="panel">
        <div class="panel-header"><div><h2>创建新导出</h2><p>输入任务 UUID 数组，支持换行、逗号分隔或 JSON 字符串数组。</p></div></div>
        <form class="panel-body create-form" @submit.prevent="openCreate">
          <div class="field"><label for="export-task-ids">任务 UUID 数组</label><textarea id="export-task-ids" v-model="taskIdsText" class="textarea mono" placeholder="每行一个任务 UUID，或粘贴 [&quot;UUID&quot;]" :disabled="Boolean(actionBusy)" /></div>
          <p v-if="createError" class="validation-error" role="alert">{{ createError }}</p>
          <div class="create-footer"><span>下一步选择 JSON / CSV / ZIP 与 include 内容。</span><button class="button button-primary" type="submit" :disabled="Boolean(actionBusy) || !taskIdsText.trim()"><AppIcon name="plus" :size="16" />配置并创建</button></div>
        </form>
      </section>
    </div>

    <ErrorNotice v-if="actionError && !deleteTarget" :error="actionError" :title="actionTitle" />

    <section class="panel exports-panel">
      <div class="panel-header"><div><h2>可查询的导出记录</h2><p>本地创建索引 {{ history.length }} 条；每条刷新均单独请求服务端，不使用模拟状态。</p></div><span class="tag">{{ records.length }} 条显示中</span></div>
      <EmptyState v-if="!records.length" icon="exports" title="此浏览器没有导出索引" description="创建导出后才会在此建立本地记录；如果你已知导出 UUID，也可以直接查询服务端。" />
      <div v-else class="export-list">
        <article v-for="record in records" :key="exportId(record)" class="export-card">
          <div class="export-card-header">
            <div class="export-identity"><span class="eyebrow">EXPORT / {{ shortId(exportId(record)) }}</span><h3 class="mono">{{ exportId(record) }}</h3><div class="cluster"><StatusBadge :status="record.status" /><span class="tag">{{ String(record.format ?? '—').toUpperCase() }}</span><span class="tag">{{ record._local ? '本浏览器创建' : 'UUID 查询结果 · 未写入本地索引' }}</span></div></div>
            <div class="export-actions">
              <button class="button button-secondary button-small" type="button" :disabled="Boolean(actionBusy)" @click="refresh(record)"><span v-if="busyFor('refresh', exportId(record))" class="spinner" /><AppIcon v-else name="refresh" :size="14" />刷新</button>
              <button class="button button-primary button-small" type="button" :disabled="Boolean(actionBusy) || !downloadable(record)" :title="downloadable(record) ? '下载导出内容' : '仅 READY、SUCCEEDED 或 COMPLETED 状态可下载'" @click="downloadRecord(record)"><span v-if="busyFor('download', exportId(record))" class="spinner" /><AppIcon v-else name="download" :size="14" />下载 content</button>
              <button class="button button-danger button-small" type="button" :disabled="Boolean(actionBusy)" @click="askDelete(record)"><AppIcon name="trash" :size="14" />DELETE</button>
            </div>
          </div>
          <dl class="definition-list export-metadata">
            <div><dt>创建时间</dt><dd>{{ formatDate(record.created_at) }}</dd></div>
            <div><dt>完成时间</dt><dd>{{ formatDate(record.completed_at ?? record.finished_at) }}</dd></div>
            <div><dt>过期时间</dt><dd>{{ formatDate(record.expires_at) }}</dd></div>
            <div><dt>任务 / 资产统计</dt><dd>{{ record.task_count ?? record.total_tasks ?? '—' }} / {{ record.asset_count ?? record.total_assets ?? '—' }}</dd></div>
            <div><dt>文件大小</dt><dd>{{ formatBytes(record.byte_size ?? record.size_bytes ?? record.file_size) }}</dd></div>
            <div><dt>最近 request_id</dt><dd class="mono">{{ record.request_id ?? '—' }}</dd></div>
          </dl>
          <div class="export-scope">
            <div><span>任务范围</span><div v-if="scopeTasks(record).length" class="id-list"><RouterLink v-for="id in scopeTasks(record)" :key="id" class="mono" :to="{ name: 'task-detail', params: { taskId: id } }">{{ id }}</RouterLink></div><p v-else>服务端记录未返回 task_ids。</p></div>
            <div><span>Include</span><div v-if="includedParts(record).length" class="cluster"><span v-for="label in includedParts(record)" :key="label" class="tag">{{ label }}</span></div><p v-else>未返回已选择的 include 项。</p></div>
          </div>
          <div v-if="record.error || record.failure_reason" class="notice notice-warning export-failure"><AppIcon name="warning" :size="17" /><p>{{ record.error?.code ?? record.error_code ?? 'EXPORT_FAILED' }} · {{ record.error?.message ?? record.failure_reason ?? record.error }}</p></div>
        </article>
      </div>
    </section>

    <ExportDialog :open="createOpen" :task-ids="createTaskIds" @close="createOpen = false" @created="handleCreated" />

    <BaseModal :open="Boolean(deleteTarget)" title="删除导出" description="DELETE 成功后会同时清理当前浏览器的本地索引；此操作不会删除来源任务。" :busy="Boolean(actionBusy)" @close="closeDelete">
      <ErrorNotice :error="actionError" :title="actionTitle" compact />
      <div class="notice notice-warning"><AppIcon name="warning" :size="18" /><p>确定删除导出 <span class="mono">{{ exportId(deleteTarget) }}</span> 吗？文件删除或元数据过期后可能无法再次下载。</p></div>
      <template #footer><button class="button button-secondary" type="button" :disabled="Boolean(actionBusy)" @click="closeDelete">取消</button><button class="button button-danger" type="button" :disabled="Boolean(actionBusy)" @click="removeRecord"><span v-if="actionBusy" class="spinner" />确认删除并清理索引</button></template>
    </BaseModal>
  </div>
</template>

<style scoped>
.exports-view { min-width: 0; }
.exports-view :deep(.page-header) { margin-bottom: 6px; }
.export-forms { display: grid; grid-template-columns: minmax(0, .85fr) minmax(0, 1.15fr); gap: 18px; align-items: start; }
.inline-form { display: flex; align-items: flex-end; gap: 10px; }
.inline-form .field { min-width: 0; flex: 1; }
.inline-form .button { flex: 0 0 auto; }
.panel-error { margin: 0 20px 20px; }
.create-form { display: flex; flex-direction: column; gap: 12px; }
.create-form .textarea { min-height: 88px; }
.create-footer { display: flex; align-items: center; justify-content: space-between; gap: 14px; }
.create-footer > span { color: var(--muted); font-size: 10px; line-height: 1.5; }
.create-footer .button { flex: 0 0 auto; }
.validation-error { margin: 0; color: var(--red); font-size: 11px; }
.exports-panel { overflow: hidden; }
.export-list { display: flex; flex-direction: column; gap: 12px; padding: 18px; }
.export-card { min-width: 0; padding: 18px; border: 1px solid var(--line); border-radius: 11px; background: rgba(8, 13, 21, .56); }
.export-card-header { display: flex; align-items: flex-start; justify-content: space-between; gap: 18px; }
.export-identity { min-width: 0; }
.export-identity h3 { margin: 0 0 11px; font-size: 12px; font-weight: 500; overflow-wrap: anywhere; }
.export-actions { display: flex; flex: 0 0 auto; flex-wrap: wrap; justify-content: flex-end; gap: 7px; }
.export-metadata { grid-template-columns: repeat(3, minmax(0, 1fr)); margin-top: 18px; padding: 16px; border: 1px solid var(--line-soft); border-radius: 8px; }
.export-metadata dd { font-size: 10px; }
.export-scope { display: grid; grid-template-columns: minmax(0, 1.3fr) minmax(0, .7fr); gap: 18px; margin-top: 18px; }
.export-scope > div > span { display: block; margin-bottom: 8px; color: var(--muted); font-size: 9px; letter-spacing: .05em; text-transform: uppercase; }
.export-scope p { margin: 0; color: var(--muted); font-size: 10px; }
.id-list { display: flex; max-height: 90px; flex-direction: column; gap: 5px; overflow-y: auto; }
.id-list a { color: var(--text-soft); font-size: 9px; overflow-wrap: anywhere; }
.id-list a:hover { color: var(--indigo); }
.export-failure { margin-top: 16px; }
.export-card .spinner, .inline-form .spinner { width: 14px; height: 14px; }
@media (max-width: 1150px) { .export-forms { grid-template-columns: 1fr; } .export-card-header { flex-direction: column; } .export-actions { justify-content: flex-start; } }
@media (max-width: 760px) { .export-metadata { grid-template-columns: repeat(2, minmax(0, 1fr)); } .export-scope { grid-template-columns: 1fr; } }
@media (max-width: 560px) { .inline-form, .create-footer { align-items: stretch; flex-direction: column; } .inline-form .button, .create-footer .button { width: 100%; } .export-metadata { grid-template-columns: 1fr; } .export-actions { width: 100%; } .export-actions .button { flex: 1; } .export-list { padding: 12px; } .export-card { padding: 14px; } }
</style>