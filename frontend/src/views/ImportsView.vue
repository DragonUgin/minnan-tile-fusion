<script setup>
import { computed, ref } from 'vue'
import { importsApi } from '../api/resources.js'
import { createRequestId } from '../api/client.js'
import { DEFAULT_PAGE_SIZE } from '../constants.js'
import { useUiStore } from '../stores/ui.js'
import { formatBytes, formatDate, listOf, shortId } from '../utils/format.js'
import AppIcon from '../components/AppIcon.vue'
import BaseModal from '../components/BaseModal.vue'
import EmptyState from '../components/EmptyState.vue'
import ErrorNotice from '../components/ErrorNotice.vue'
import LoadingState from '../components/LoadingState.vue'
import PageHeader from '../components/PageHeader.vue'
import PaginationBar from '../components/PaginationBar.vue'
import StatusBadge from '../components/StatusBadge.vue'

const ui = useUiStore()
const sourceRootKey = ref('')
const inventoryOnly = ref(false)
const mappingFormat = ref('csv')
const mappingFile = ref(null)
const localSha256 = ref('')
const serverSha256 = ref('')
const mappingAssetId = ref('')
const hashing = ref(false)
const uploadBusy = ref(false)
const uploadError = ref(null)
const uploadKey = ref('')
const validateBusy = ref(false)
const validateError = ref(null)
const validationResult = ref(null)
const batch = ref(null)
const batchInput = ref('')
const activeBatchId = ref('')
const validatedMappingAssetId = ref('')
const batchBusy = ref(false)
const batchError = ref(null)
const issues = ref([])
const issuePage = ref(1)
const issuePageSize = ref(DEFAULT_PAGE_SIZE)
const issueTotal = ref(0)
const issuesBusy = ref(false)
const issuesError = ref(null)
const expectedLockVersion = ref(0)
const actionBusy = ref('')
const actionError = ref(null)
const commitOpen = ref(false)
const commitKey = ref('')
let fileSequence = 0

const batchView = computed(() => batch.value?.batch ?? batch.value ?? {})
const currentBatchId = computed(() => batchView.value.batch_id ?? batchView.value.id ?? activeBatchId.value)
const currentStatus = computed(() => String(batchView.value.status ?? batchView.value.phase ?? '').toLowerCase())
const validationRequestHash = computed(() => batchView.value.validation_request_hash ?? validationResult.value?.validation_request_hash ?? '')
const batchMappingAssetId = computed(() => batchView.value.mapping_asset_id ?? validatedMappingAssetId.value ?? '')
const hasMappedBatch = computed(() => Boolean(batchMappingAssetId.value))
const canUpload = computed(() => Boolean(mappingFile.value && localSha256.value && !hashing.value && !uploadBusy.value && !mappingAssetId.value))
const canValidate = computed(() => Boolean(sourceRootKey.value.trim() && !validateBusy.value && !uploadBusy.value && !hashing.value && (inventoryOnly.value || (mappingAssetId.value && localSha256.value))))
const canCommit = computed(() => Boolean(currentBatchId.value && hasMappedBatch.value && currentStatus.value === 'validated' && validationRequestHash.value && expectedLockVersion.value !== '' && expectedLockVersion.value !== null && Number.isInteger(Number(expectedLockVersion.value)) && Number(expectedLockVersion.value) >= 0 && !actionBusy.value))
const canCancel = computed(() => Boolean(batch.value && currentBatchId.value && currentStatus.value && !['committed', 'cancelled', 'committing'].includes(currentStatus.value) && !actionBusy.value))
const stats = computed(() => {
  const source = batchView.value.statistics ?? batchView.value.stats ?? batchView.value
  return [
    { key: 'total_count', label: '清单条目', value: source.total_count },
    { key: 'valid_count', label: '有效条目', value: source.valid_count },
    { key: 'error_count', label: '错误', value: source.error_count },
    { key: 'warning_count', label: '警告', value: source.warning_count }
  ]
})

function clearMapping() {
  fileSequence += 1
  mappingFile.value = null
  localSha256.value = ''
  serverSha256.value = ''
  mappingAssetId.value = ''
  uploadKey.value = ''
  hashing.value = false
  uploadBusy.value = false
  uploadError.value = null
}

function switchMode() {
  clearMapping()
  validateError.value = null
}

function fileExtension(file) {
  return file?.name?.split('.').pop()?.toLowerCase() ?? ''
}

async function onFileChange(event) {
  const selected = event.target.files?.[0] ?? null
  const sequence = ++fileSequence
  mappingFile.value = selected
  localSha256.value = ''
  serverSha256.value = ''
  mappingAssetId.value = ''
  uploadKey.value = ''
  uploadError.value = null
  if (!selected) return
  const extension = fileExtension(selected)
  if (!['csv', 'json'].includes(extension)) {
    uploadError.value = new Error('映射文件扩展名必须为 .csv 或 .json')
    return
  }
  mappingFormat.value = extension
  hashing.value = true
  try {
    if (!globalThis.crypto?.subtle) throw new Error('当前浏览器环境不支持 Web Crypto SHA-256，请使用安全上下文或 localhost')
    const bytes = await selected.arrayBuffer()
    const digest = await globalThis.crypto.subtle.digest('SHA-256', bytes)
    const hash = Array.from(new Uint8Array(digest), value => value.toString(16).padStart(2, '0')).join('')
    if (sequence !== fileSequence) return
    localSha256.value = hash
  } catch (error) {
    if (sequence === fileSequence) uploadError.value = error
  } finally {
    if (sequence === fileSequence) hashing.value = false
  }
}

async function uploadMapping() {
  if (!canUpload.value) return
  uploadBusy.value = true
  uploadError.value = null
  if (!uploadKey.value) uploadKey.value = createRequestId()
  try {
    const form = new FormData()
    form.append('file', mappingFile.value)
    const response = await importsApi.uploadMapping(form, uploadKey.value)
    const data = response.data ?? {}
    const assetId = data.mapping_asset_id ?? data.asset_id ?? data.id ?? ''
    const returnedHash = String(data.sha256 ?? data.mapping_sha256 ?? data.content_sha256 ?? '').toLowerCase()
    if (!assetId) throw new Error('上传响应缺少 mapping_asset_id，不能继续校验')
    if (returnedHash && returnedHash !== localSha256.value) throw new Error('服务端返回的映射 SHA-256 与本地计算结果不一致，已阻止校验')
    mappingAssetId.value = assetId
    serverSha256.value = returnedHash
    ui.notify('映射文件已上传到受控暂存资产，尚未校验或提交', 'success')
  } catch (error) {
    uploadError.value = error
    ui.notifyError(error)
  } finally {
    uploadBusy.value = false
  }
}

async function validateImport() {
  if (!canValidate.value) return
  validateBusy.value = true
  validateError.value = null
  actionError.value = null
  const body = {
    source_root_key: sourceRootKey.value.trim(),
    mapping_format: inventoryOnly.value ? null : mappingFormat.value,
    mapping_asset_id: inventoryOnly.value ? null : mappingAssetId.value,
    expected_mapping_sha256: inventoryOnly.value ? null : localSha256.value
  }
  try {
    const response = await importsApi.validate(body)
    validationResult.value = response.data ?? {}
    batch.value = validationResult.value.batch ?? validationResult.value
    validatedMappingAssetId.value = body.mapping_asset_id ?? ''
    const id = validationResult.value.batch_id ?? validationResult.value.id ?? batch.value?.batch_id ?? batch.value?.id ?? ''
    activeBatchId.value = id
    batchInput.value = id
    expectedLockVersion.value = Number(batch.value?.lock_version ?? 0)
    issuePage.value = 1
    issues.value = []
    issueTotal.value = 0
    ui.notify(inventoryOnly.value ? 'unmapped 盘点校验已创建，未自动提交' : '校验批次已创建，未自动提交', 'success')
    if (id) await loadBatch(id, 1)
  } catch (error) {
    validateError.value = error
    ui.notifyError(error)
  } finally {
    validateBusy.value = false
  }
}

async function refreshBatch(id = currentBatchId.value) {
  if (!id) return
  batchBusy.value = true
  batchError.value = null
  try {
    const response = await importsApi.get(id)
    batch.value = response.data
    activeBatchId.value = id
    batchInput.value = id
    expectedLockVersion.value = Number(batchView.value.lock_version ?? 0)
  } catch (error) {
    batchError.value = error
  } finally {
    batchBusy.value = false
  }
}

async function loadIssues(id = currentBatchId.value, targetPage = issuePage.value) {
  if (!id) return
  issuesBusy.value = true
  issuesError.value = null
  try {
    const response = await importsApi.issues(id, { page: targetPage, page_size: issuePageSize.value })
    const result = listOf(response.data)
    issues.value = result.items
    issuePage.value = result.page
    issuePageSize.value = result.pageSize
    issueTotal.value = result.total
  } catch (error) {
    issuesError.value = error
  } finally {
    issuesBusy.value = false
  }
}

async function loadBatch(id, targetPage = 1) {
  await Promise.all([refreshBatch(id), loadIssues(id, targetPage)])
}

function openExistingBatch() {
  const id = batchInput.value.trim()
  if (!id) {
    batchError.value = new Error('请输入要读取的批次 ID')
    return
  }
  batch.value = null
  validationResult.value = null
  validatedMappingAssetId.value = ''
  activeBatchId.value = id
  issues.value = []
  issuePage.value = 1
  issueTotal.value = 0
  actionError.value = null
  loadBatch(id, 1)
}

function openCommit() {
  if (!canCommit.value) {
    ui.notify(hasMappedBatch.value ? '当前批次状态或锁版本不允许提交，请刷新批次' : '缺少映射的批次只能 unmapped 盘点，不能提交', 'info')
    return
  }
  actionError.value = null
  commitKey.value = createRequestId()
  commitOpen.value = true
}

async function commitBatch() {
  if (!canCommit.value) return
  actionBusy.value = 'commit'
  actionError.value = null
  try {
    const id = currentBatchId.value
    const response = await importsApi.commit(id, {
      validation_request_hash: validationRequestHash.value,
      expected_lock_version: Number(expectedLockVersion.value)
    }, commitKey.value)
    batch.value = response.data
    commitOpen.value = false
    commitKey.value = ''
    ui.notify('显式提交请求已发送，正在读取服务端批次状态', 'success')
    await loadBatch(id, issuePage.value)
  } catch (error) {
    actionError.value = error
    ui.notifyError(error)
  } finally {
    actionBusy.value = ''
  }
}

async function cancelBatch() {
  if (!canCancel.value || !window.confirm('确定取消这个未提交批次吗？')) return
  actionBusy.value = 'cancel'
  actionError.value = null
  try {
    const id = currentBatchId.value
    const response = await importsApi.cancel(id, {})
    batch.value = response.data
    ui.notify('批次取消请求已完成', 'success')
    await loadBatch(id, issuePage.value)
  } catch (error) {
    actionError.value = error
    ui.notifyError(error)
  } finally {
    actionBusy.value = ''
  }
}
</script>

<template>
  <div class="stack imports-view">
    <PageHeader
      eyebrow="TWO-PHASE SAMPLE IMPORT"
      title="样本导入"
      description="先上传映射并校验，再由管理员显式提交。上传、校验和提交是三个独立动作，任何校验结果都不会自动提交。"
    />

    <div class="import-layout">
      <section class="panel setup-panel">
        <div class="panel-header"><div><h2 class="panel-title"><AppIcon name="upload" :size="18" />校验输入</h2><p>source_root_key 仅接受服务端 allowlist 逻辑键，不接受任意绝对路径。</p></div><span class="step-mark">01</span></div>
        <div class="panel-body stack">
          <div class="mode-switch" role="group" aria-label="导入模式">
            <button class="mode-option" :class="{ 'mode-active': !inventoryOnly }" type="button" :disabled="hashing || uploadBusy || validateBusy" @click="inventoryOnly = false; switchMode()"><AppIcon name="import" :size="18" /><span><strong>映射校验</strong><small>CSV / JSON 映射</small></span></button>
            <button class="mode-option" :class="{ 'mode-active': inventoryOnly }" type="button" :disabled="hashing || uploadBusy || validateBusy" @click="inventoryOnly = true; switchMode()"><AppIcon name="archive" :size="18" /><span><strong>无映射盘点</strong><small>仅 unmapped 清单</small></span></button>
          </div>
          <div v-if="inventoryOnly" class="notice notice-warning"><AppIcon name="warning" :size="18" /><p>未提供映射时只生成相对路径、文件事实、解码问题与 unmapped 状态，不推断标签，禁止正式训练提交。</p></div>
          <div class="field"><label for="source-root">source_root_key</label><input id="source-root" v-model="sourceRootKey" class="input mono" :disabled="validateBusy" placeholder="服务端 allowlist 逻辑键"><p class="field-hint">不要填写本地目录、绝对路径或未经登记的候选值。</p></div>

          <template v-if="!inventoryOnly">
            <div class="field"><label for="mapping-file">CSV / JSON 映射文件</label><input id="mapping-file" class="input" type="file" accept=".csv,.json,text/csv,application/json" :disabled="hashing || uploadBusy || validateBusy" @change="onFileChange"><p class="field-hint">选择文件后在浏览器中计算原始字节 SHA-256，再显式上传。</p></div>
            <div v-if="mappingFile" class="file-summary">
              <div><AppIcon name="archive" :size="18" /><span><strong>{{ mappingFile.name }}</strong><small>{{ formatBytes(mappingFile.size) }} · {{ mappingFormat }}</small></span><StatusBadge v-if="hashing" status="running" label="计算哈希" /><StatusBadge v-else-if="localSha256" status="succeeded" label="哈希就绪" /></div>
              <dl><dt>本地 SHA-256</dt><dd class="mono">{{ hashing ? '正在计算…' : localSha256 || '尚未计算' }}</dd></dl>
            </div>
            <ErrorNotice :error="uploadError" title="映射文件处理失败" compact />
            <button class="button button-secondary upload-button" type="button" :disabled="!canUpload" @click="uploadMapping"><span v-if="uploadBusy" class="spinner" /><AppIcon v-else name="upload" :size="17" />{{ mappingAssetId ? '映射已上传' : uploadBusy ? '正在上传' : '上传映射文件' }}</button>
            <div class="form-grid mapping-fields">
              <div class="field"><label for="mapping-format">mapping_format</label><select id="mapping-format" v-model="mappingFormat" class="select" disabled><option value="csv">csv</option><option value="json">json</option></select></div>
              <div class="field"><label for="mapping-asset">mapping_asset_id</label><input id="mapping-asset" :value="mappingAssetId" class="input mono" readonly placeholder="上传后由服务端返回"></div>
              <div class="field field-full"><label for="expected-hash">expected_mapping_sha256</label><input id="expected-hash" :value="localSha256" class="input mono" readonly placeholder="选择文件后计算"><p v-if="serverSha256" class="field-hint">服务端哈希已核对一致。</p></div>
            </div>
          </template>
          <ErrorNotice :error="validateError" title="校验批次创建失败" compact />
          <button class="button button-primary validate-button" type="button" :disabled="!canValidate" @click="validateImport"><span v-if="validateBusy" class="spinner" /><AppIcon v-else name="check" :size="17" />{{ inventoryOnly ? '创建 unmapped 盘点校验' : '仅创建校验批次' }}</button>
          <p class="no-auto-commit"><AppIcon name="lock" :size="14" />此按钮只调用 validate，不会调用 commit。</p>
        </div>
      </section>

      <section class="panel batch-panel">
        <div class="panel-header"><div><h2 class="panel-title"><AppIcon name="monitoring" :size="18" />批次状态</h2><p>手动读取状态、统计与锁版本，不通过轮询隐式推进流程。</p></div><span class="step-mark">02</span></div>
        <div class="panel-body stack">
          <form class="batch-lookup" @submit.prevent="openExistingBatch"><div class="field"><label for="batch-id">批次 ID</label><input id="batch-id" v-model="batchInput" class="input mono" placeholder="校验返回或已有 batch_id"></div><button class="button button-secondary" type="submit" :disabled="batchBusy || issuesBusy"><AppIcon name="search" :size="16" />读取</button></form>
          <ErrorNotice :error="batchError" title="批次状态读取失败" compact @retry="refreshBatch()" />
          <ErrorNotice :error="actionError" title="批次操作失败" compact />
          <EmptyState v-if="!currentBatchId && !batchBusy" icon="import" title="尚未选择批次" description="创建校验批次，或输入已有批次 ID 读取真实状态。" />
          <LoadingState v-if="batchBusy && !currentBatchId" label="正在读取导入批次" />
          <template v-if="currentBatchId">
            <div class="batch-heading"><div><span class="eyebrow">BATCH</span><code>{{ currentBatchId }}</code></div><StatusBadge :status="batchView.status ?? batchView.phase" /></div>
            <div class="stats-grid"><div v-for="stat in stats" :key="stat.key" class="stat-card"><span>{{ stat.label }}</span><strong>{{ stat.value ?? '—' }}</strong><small>{{ stat.key }}</small></div></div>
            <dl class="definition-list batch-definitions">
              <div><dt>source_root_key</dt><dd class="mono">{{ batchView.source_root_key || '—' }}</dd></div>
              <div><dt>mapping_asset_id</dt><dd class="mono">{{ batchMappingAssetId || '无映射' }}</dd></div>
              <div><dt>校验过期时间</dt><dd>{{ formatDate(batchView.validation_expires_at) }}</dd></div>
              <div><dt>完成时间</dt><dd>{{ formatDate(batchView.completed_at) }}</dd></div>
              <div class="hash-definition"><dt>validation_request_hash</dt><dd class="mono">{{ validationRequestHash || '—' }}</dd></div>
            </dl>
            <div v-if="!hasMappedBatch" class="notice notice-warning"><AppIcon name="warning" :size="18" /><p>这是无映射批次，只能查看 unmapped 盘点与 issues，提交入口已禁用。</p></div>
            <div class="commit-controls">
              <div class="field"><label for="lock-version">expected_lock_version</label><input id="lock-version" v-model.number="expectedLockVersion" class="input mono" type="number" min="0" step="1" :disabled="Boolean(actionBusy)"></div>
              <button class="button button-secondary" type="button" :disabled="batchBusy || Boolean(actionBusy)" @click="refreshBatch()"><AppIcon name="refresh" :size="16" />刷新状态</button>
            </div>
            <div class="button-row batch-actions"><button class="button button-primary" type="button" :disabled="!canCommit" :title="hasMappedBatch ? '仅 validated 批次可显式提交' : '无映射批次只能盘点'" @click="openCommit"><AppIcon name="play" :size="16" />显式提交</button><button class="button button-danger" type="button" :disabled="!canCancel" @click="cancelBatch"><span v-if="actionBusy === 'cancel'" class="spinner" /><AppIcon v-else name="close" :size="16" />取消批次</button></div>
          </template>
        </div>
      </section>
    </div>

    <section v-if="currentBatchId" class="panel issues-panel">
      <div class="panel-header"><div><h2 class="panel-title"><AppIcon name="warning" :size="18" />校验 Issues</h2><p>问题与上下文直接来自当前批次分页接口。</p></div><button class="button button-secondary button-small" type="button" :disabled="issuesBusy" @click="loadIssues()"><AppIcon name="refresh" :size="15" />刷新</button></div>
      <ErrorNotice v-if="issuesError" class="issues-error" :error="issuesError" title="Issues 读取失败" compact @retry="loadIssues()" />
      <LoadingState v-if="issuesBusy" label="正在读取批次 issues" />
      <EmptyState v-else-if="!issues.length" title="本页没有 issues" description="服务端当前页未返回错误或警告记录。" />
      <div v-else class="table-wrap"><table class="data-table issues-table"><thead><tr><th>级别</th><th>定位</th><th>代码与说明</th><th>字段 / 上下文</th></tr></thead><tbody><tr v-for="issue in issues" :key="issue.issue_id ?? issue.id"><td><StatusBadge :status="issue.severity === 'error' ? 'FAILED' : 'PENDING'" :label="issue.severity" /></td><td><strong v-if="issue.row_number !== null && issue.row_number !== undefined">行 {{ issue.row_number }}</strong><div class="issue-path mono">{{ issue.relative_path || '—' }}</div></td><td><code class="issue-code">{{ issue.code }}</code><div class="issue-message">{{ issue.message }}</div></td><td><span class="tag">{{ issue.field || '未指定字段' }}</span><details v-if="issue.context_json ?? issue.context" class="issue-context"><summary>查看上下文</summary><pre>{{ JSON.stringify(issue.context_json ?? issue.context, null, 2) }}</pre></details></td></tr></tbody></table></div>
      <PaginationBar v-if="issueTotal" :page="issuePage" :page-size="issuePageSize" :total="issueTotal" :busy="issuesBusy" @change="value => loadIssues(currentBatchId, value)" />
    </section>

    <BaseModal :open="commitOpen" title="显式提交校验批次" description="提交与校验使用同一请求哈希和预期锁版本；此动作不会由校验成功自动触发。" :busy="actionBusy === 'commit'" @close="commitOpen = false">
      <div class="stack">
        <div class="notice notice-warning"><AppIcon name="warning" :size="18" /><p>请确认目录与映射自校验后未变化。若服务端判定校验已过期，必须重新 validate。</p></div>
        <dl class="definition-list"><div><dt>批次</dt><dd class="mono">{{ currentBatchId }}</dd></div><div><dt>expected_lock_version</dt><dd class="mono">{{ expectedLockVersion }}</dd></div><div class="commit-hash"><dt>validation_request_hash</dt><dd class="mono">{{ validationRequestHash }}</dd></div></dl>
        <ErrorNotice :error="actionError" title="提交失败" compact />
      </div>
      <template #footer><button class="button button-secondary" type="button" :disabled="Boolean(actionBusy)" @click="commitOpen = false">返回检查</button><button class="button button-primary" type="button" :disabled="!canCommit" @click="commitBatch"><span v-if="actionBusy === 'commit'" class="spinner" />确认提交</button></template>
    </BaseModal>
  </div>
</template>

<style scoped>
.imports-view {
  min-width: 0;
}

.import-layout {
  display: grid;
  grid-template-columns: minmax(0, 1fr) minmax(0, 1fr);
  align-items: start;
  gap: 18px;
}

.step-mark {
  color: var(--line-bright);
  font-family: "Cascadia Code", Consolas, monospace;
  font-size: 24px;
  line-height: 1;
}

.mode-switch {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 9px;
}

.mode-option {
  display: flex;
  min-width: 0;
  align-items: center;
  gap: 11px;
  padding: 13px;
  color: var(--muted);
  border: 1px solid var(--line);
  border-radius: 9px;
  background: #0a0f18;
  cursor: pointer;
  text-align: left;
}

.mode-option:hover:not(:disabled),
.mode-active {
  color: var(--text);
  border-color: var(--indigo-strong);
  background: var(--indigo-dim);
}

.mode-option:disabled {
  cursor: not-allowed;
  opacity: 0.5;
}

.mode-option > span {
  display: flex;
  min-width: 0;
  flex-direction: column;
  gap: 4px;
}

.mode-option strong {
  font-size: 12px;
}

.mode-option small {
  color: var(--muted);
  font-size: 10px;
}

.file-summary {
  overflow: hidden;
  border: 1px solid var(--line);
  border-radius: 9px;
  background: rgba(130, 144, 255, 0.035);
}

.file-summary > div {
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 13px;
}

.file-summary > div > span {
  display: flex;
  min-width: 0;
  flex: 1;
  flex-direction: column;
  gap: 4px;
}

.file-summary strong {
  overflow: hidden;
  font-size: 12px;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.file-summary small {
  color: var(--muted);
  font-size: 10px;
}

.file-summary dl {
  margin: 0;
  padding: 12px 13px;
  border-top: 1px solid var(--line-soft);
}

.file-summary dt {
  margin-bottom: 5px;
  color: var(--muted);
  font-size: 9px;
}

.file-summary dd {
  margin: 0;
  color: #bdc7ff;
  font-size: 10px;
  line-height: 1.6;
  overflow-wrap: anywhere;
}

.upload-button,
.validate-button {
  width: 100%;
}

.mapping-fields {
  padding-top: 4px;
}

.no-auto-commit {
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 7px;
  margin: -6px 0 0;
  color: var(--muted);
  font-size: 10px;
}

.batch-lookup {
  display: flex;
  align-items: flex-end;
  gap: 9px;
}

.batch-lookup .field {
  flex: 1;
}

.batch-heading {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 14px;
}

.batch-heading code {
  display: block;
  color: var(--text-soft);
  font-family: "Cascadia Code", Consolas, monospace;
  font-size: 10px;
  overflow-wrap: anywhere;
}

.stats-grid {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 8px;
}

.stat-card {
  min-width: 0;
  padding: 12px;
  border: 1px solid var(--line);
  border-radius: 8px;
  background: #0a0f18;
}

.stat-card span,
.stat-card strong,
.stat-card small {
  display: block;
}

.stat-card span {
  color: var(--text-soft);
  font-size: 10px;
}

.stat-card strong {
  margin: 8px 0 5px;
  font-family: "Cascadia Code", Consolas, monospace;
  font-size: 22px;
  font-weight: 500;
}

.stat-card small {
  overflow: hidden;
  color: var(--muted);
  font-family: "Cascadia Code", Consolas, monospace;
  font-size: 8px;
  text-overflow: ellipsis;
}

.batch-definitions {
  grid-template-columns: 1fr;
  gap: 13px;
  padding: 14px;
  border: 1px solid var(--line);
  border-radius: 9px;
}

.hash-definition dd,
.commit-hash dd {
  word-break: break-all;
}

.commit-controls {
  display: grid;
  grid-template-columns: minmax(0, 1fr) auto;
  align-items: end;
  gap: 10px;
}

.batch-actions .button {
  flex: 1;
}

.issues-error {
  margin: 16px 18px 0;
}

.issues-table {
  min-width: 900px;
}

.issue-path {
  max-width: 260px;
  margin-top: 5px;
  color: var(--muted);
  font-size: 10px;
  overflow-wrap: anywhere;
}

.issue-code {
  color: #e2bca8;
  font-family: "Cascadia Code", Consolas, monospace;
  font-size: 10px;
}

.issue-message {
  max-width: 400px;
  margin-top: 6px;
  line-height: 1.6;
}

.issue-context {
  margin-top: 9px;
  color: var(--muted);
  font-size: 10px;
}

.issue-context pre {
  max-width: 300px;
  max-height: 200px;
  padding: 10px;
  overflow: auto;
  color: var(--text-soft);
  border: 1px solid var(--line);
  border-radius: 6px;
  background: #080c13;
  white-space: pre-wrap;
  overflow-wrap: anywhere;
}

@media (max-width: 1200px) {
  .import-layout {
    grid-template-columns: 1fr;
  }
}

@media (max-width: 620px) {
  .mode-switch,
  .stats-grid {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }

  .batch-lookup,
  .commit-controls {
    align-items: stretch;
    grid-template-columns: 1fr;
  }

  .batch-lookup {
    flex-direction: column;
  }

  .batch-actions {
    flex-direction: column;
  }

  .batch-actions .button {
    width: 100%;
  }
}

@media (max-width: 400px) {
  .mode-switch {
    grid-template-columns: 1fr;
  }
}
</style>