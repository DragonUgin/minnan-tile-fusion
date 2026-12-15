<script setup>
import { computed, onMounted, reactive, ref } from 'vue'
import { samplesApi } from '../api/resources.js'
import { createRequestId } from '../api/client.js'
import { DEFAULT_PAGE_SIZE } from '../constants.js'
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

const ui = useUiStore()
const rows = ref([])
const page = ref(1)
const pageSize = ref(DEFAULT_PAGE_SIZE)
const total = ref(0)
const listBusy = ref(false)
const listError = ref(null)
const filterDraft = reactive({ pattern_id: '', physical_tile_id: '', import_batch_id: '', split: '', source: '' })
const filters = reactive({ pattern_id: '', physical_tile_id: '', import_batch_id: '', split: '', source: '' })
const detailOpen = ref(false)
const detailBusy = ref(false)
const detailError = ref(null)
const detail = ref(null)
const detailId = ref('')
const detailMode = ref('view')
const actionBusy = ref('')
const actionError = ref(null)
const governanceForm = reactive({ physical_tile_id: '', capture_batch_id: '', variant: '', split: '', source: '' })
const labelsJson = ref('[]')
const labelsKey = ref('')
const rejectReason = ref('')

const sample = computed(() => detail.value?.sample ?? detail.value ?? {})
const labels = computed(() => {
  const value = detail.value?.labels ?? detail.value?.sample_patterns ?? sample.value?.labels ?? sample.value?.sample_patterns
  return Array.isArray(value) ? value : []
})
const assets = computed(() => {
  const value = detail.value?.assets ?? sample.value?.assets
  if (Array.isArray(value)) return value
  if (value && typeof value === 'object') return [value]
  if (sample.value?.asset) return [sample.value.asset]
  return sample.value?.asset_id ? [{ asset_id: sample.value.asset_id, sha256: sample.value.sha256 }] : []
})
const lineage = computed(() => detail.value?.source_lineage ?? detail.value?.lineage ?? sample.value?.source_lineage ?? sample.value?.lineage ?? null)
const detailTitle = computed(() => ({
  view: '样本详情', governance: '样本治理', labels: '确认多标签', reject: '拒绝样本'
}[detailMode.value] ?? '样本详情'))

function sampleId(value) {
  return value?.sample_id ?? value?.id ?? ''
}

function assetId(asset) {
  return asset?.asset_id ?? asset?.id ?? ''
}

function labelPattern(label) {
  return label?.pattern?.name ?? label?.pattern_name ?? label?.pattern?.code ?? label?.pattern_code ?? label?.pattern_id ?? '—'
}

function primaryLabel(value) {
  const direct = value?.primary_pattern?.name ?? value?.primary_pattern?.code ?? value?.primary_pattern_name ?? value?.primary_pattern_code
  if (direct) return direct
  const source = value?.labels ?? value?.sample_patterns ?? (value === sample.value ? labels.value : [])
  const primary = source.find?.(label => label.label_role === 'primary')
  return primary ? labelPattern(primary) : '—'
}

function nullable(value) {
  const result = String(value ?? '').trim()
  return result || null
}

async function loadSamples() {
  listBusy.value = true
  listError.value = null
  try {
    const response = await samplesApi.list({
      page: page.value,
      page_size: pageSize.value,
      pattern_id: filters.pattern_id || undefined,
      physical_tile_id: filters.physical_tile_id || undefined,
      import_batch_id: filters.import_batch_id || undefined,
      split: filters.split || undefined,
      source: filters.source || undefined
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
  Object.keys(filters).forEach(key => { filters[key] = filterDraft[key].trim() })
  page.value = 1
  loadSamples()
}

function resetFilters() {
  Object.keys(filterDraft).forEach(key => { filterDraft[key] = '' })
  applyFilters()
}

function changePage(value) {
  page.value = value
  loadSamples()
}

async function openDetail(value) {
  detailId.value = sampleId(value)
  detail.value = null
  detailError.value = null
  actionError.value = null
  detailMode.value = 'view'
  detailOpen.value = true
  await refreshDetail()
}

async function refreshDetail() {
  if (!detailId.value) return
  detailBusy.value = true
  detailError.value = null
  try {
    const response = await samplesApi.get(detailId.value)
    detail.value = response.data
  } catch (error) {
    detailError.value = error
  } finally {
    detailBusy.value = false
  }
}

function setMode(mode) {
  actionError.value = null
  detailMode.value = mode
}

function beginGovernance() {
  Object.assign(governanceForm, {
    physical_tile_id: sample.value.physical_tile_id ?? '',
    capture_batch_id: sample.value.capture_batch_id ?? '',
    variant: sample.value.variant ?? '',
    split: sample.value.split ?? '',
    source: sample.value.source ?? ''
  })
  setMode('governance')
}

async function saveGovernance() {
  actionBusy.value = 'governance'
  actionError.value = null
  try {
    await samplesApi.update(detailId.value, {
      physical_tile_id: nullable(governanceForm.physical_tile_id),
      capture_batch_id: nullable(governanceForm.capture_batch_id),
      variant: nullable(governanceForm.variant),
      split: nullable(governanceForm.split),
      source: nullable(governanceForm.source)
    })
    ui.notify('样本治理信息已更新，原图未修改', 'success')
    detailMode.value = 'view'
    await Promise.all([refreshDetail(), loadSamples()])
  } catch (error) {
    actionError.value = error
    ui.notifyError(error)
  } finally {
    actionBusy.value = ''
  }
}

function editableLabel(label) {
  return {
    pattern_id: label.pattern_id ?? label.pattern?.pattern_id ?? label.pattern?.id ?? '',
    label_role: label.label_role ?? 'secondary',
    confirmation_status: label.confirmation_status ?? 'confirmed',
    mapping_source: label.mapping_source ?? 'manual'
  }
}

function beginLabels() {
  labelsJson.value = JSON.stringify(labels.value.map(editableLabel), null, 2)
  labelsKey.value = createRequestId()
  setMode('labels')
}

function parseLabels() {
  const parsed = JSON.parse(labelsJson.value)
  if (!Array.isArray(parsed) || !parsed.length) throw new Error('多标签 JSON 必须是非空对象数组')
  const result = parsed.map(item => {
    if (!item || typeof item !== 'object' || Array.isArray(item)) throw new Error('每个标签都必须是 JSON 对象')
    const patternId = String(item.pattern_id ?? '').trim()
    const labelRole = String(item.label_role ?? '').trim()
    const confirmationStatus = String(item.confirmation_status ?? '').trim()
    if (!patternId || !labelRole || !confirmationStatus) throw new Error('每个标签均需 pattern_id、label_role 和 confirmation_status')
    const label = { pattern_id: patternId, label_role: labelRole, confirmation_status: confirmationStatus }
    const mappingSource = String(item.mapping_source ?? '').trim()
    if (mappingSource) label.mapping_source = mappingSource
    return label
  })
  if (result.filter(label => label.label_role === 'primary').length !== 1) throw new Error('必须且只能提供一个 label_role 为 primary 的主标签')
  return result
}

async function saveLabels() {
  actionBusy.value = 'labels'
  actionError.value = null
  try {
    const confirmedLabels = parseLabels()
    await samplesApi.labels(detailId.value, { labels: confirmedLabels }, labelsKey.value)
    labelsKey.value = ''
    ui.notify('主标签与多标签已提交确认，训练资格由服务端计算', 'success')
    detailMode.value = 'view'
    await Promise.all([refreshDetail(), loadSamples()])
  } catch (error) {
    actionError.value = error
    ui.notifyError(error)
  } finally {
    actionBusy.value = ''
  }
}

function beginReject() {
  rejectReason.value = ''
  setMode('reject')
}

async function rejectSample() {
  if (!rejectReason.value.trim()) return
  actionBusy.value = 'reject'
  actionError.value = null
  try {
    await samplesApi.reject(detailId.value, { reason: rejectReason.value.trim() })
    ui.notify('样本已标记为不可用', 'success')
    detailMode.value = 'view'
    await Promise.all([refreshDetail(), loadSamples()])
  } catch (error) {
    actionError.value = error
    ui.notifyError(error)
  } finally {
    actionBusy.value = ''
  }
}

async function removeSample(value) {
  const id = sampleId(value)
  if (!id || !window.confirm(`确定软删除样本 ${shortId(id)} 吗？模型冻结快照不会被删除。`)) return
  actionBusy.value = `delete:${id}`
  actionError.value = null
  try {
    await samplesApi.remove(id)
    ui.notify('样本已软删除', 'success')
    if (detailId.value === id) detailOpen.value = false
    if (rows.value.length === 1 && page.value > 1) page.value -= 1
    await loadSamples()
  } catch (error) {
    actionError.value = error
    ui.notifyError(error)
  } finally {
    actionBusy.value = ''
  }
}

onMounted(loadSamples)
</script>

<template>
  <div class="stack samples-view">
    <PageHeader
      eyebrow="SAMPLE GOVERNANCE"
      title="样本治理"
      description="按真实档案筛选样本，核对资产、多标签与来源谱系；治理操作不修改原图，训练资格由服务端判定。"
    >
      <template #actions>
        <button class="button button-secondary" type="button" :disabled="listBusy" @click="loadSamples"><AppIcon name="refresh" :size="17" />刷新样本</button>
      </template>
    </PageHeader>

    <form class="filter-bar sample-filters" @submit.prevent="applyFilters">
      <div class="field"><label for="filter-pattern">标签图案 ID</label><input id="filter-pattern" v-model="filterDraft.pattern_id" class="input mono" placeholder="pattern_id"></div>
      <div class="field"><label for="filter-tile">实物编号</label><input id="filter-tile" v-model="filterDraft.physical_tile_id" class="input" placeholder="physical_tile_id"></div>
      <div class="field"><label for="filter-batch">导入批次</label><input id="filter-batch" v-model="filterDraft.import_batch_id" class="input mono" placeholder="import_batch_id"></div>
      <div class="field"><label for="filter-split">Split</label><select id="filter-split" v-model="filterDraft.split" class="select"><option value="">全部</option><option value="train">train</option><option value="validation">validation</option><option value="test">test</option></select></div>
      <div class="field"><label for="filter-source">来源</label><input id="filter-source" v-model="filterDraft.source" class="input" placeholder="受控来源标识"></div>
      <div class="filter-actions"><button class="button button-primary" type="submit" :disabled="listBusy">筛选</button><button class="button button-ghost" type="button" :disabled="listBusy" @click="resetFilters">重置</button></div>
    </form>

    <ErrorNotice :error="listError" @retry="loadSamples" />
    <ErrorNotice v-if="!detailOpen" :error="actionError" title="样本操作失败" compact />

    <section class="panel">
      <div class="panel-header">
        <div><h2 class="panel-title"><AppIcon name="samples" :size="18" />样本档案</h2><p>主标签、训练资格和状态均展示服务端返回值。</p></div>
        <span class="tag">{{ total }} 条</span>
      </div>
      <LoadingState v-if="listBusy" label="正在读取样本档案" />
      <EmptyState v-else-if="!rows.length" icon="samples" title="没有匹配的样本" description="调整标签、实物、批次、split 或来源筛选条件。" />
      <div v-else class="table-wrap">
        <table class="data-table sample-table">
          <thead><tr><th>样本 / 资产</th><th>主标签</th><th>实物 / 拍摄批次</th><th>Split / 来源</th><th>标签状态</th><th>训练资格</th><th><span class="sr-only">操作</span></th></tr></thead>
          <tbody>
            <tr v-for="item in rows" :key="sampleId(item)">
              <td><button class="table-link name-button" type="button" @click="openDetail(item)"><strong class="mono">{{ shortId(sampleId(item)) }}</strong><AppIcon name="arrow" :size="14" /></button><div class="cell-subtitle mono">asset: {{ shortId(item.asset_id ?? item.asset?.id) }}</div></td>
              <td><strong>{{ primaryLabel(item) }}</strong><div v-if="item.variant" class="cell-subtitle">{{ item.variant }}</div></td>
              <td><span>{{ item.physical_tile_id || '—' }}</span><div class="cell-subtitle">{{ item.capture_batch_id || '未提供拍摄批次' }}</div></td>
              <td><span class="tag">{{ item.split || '未划分' }}</span><div class="cell-subtitle">{{ item.source || '—' }}</div></td>
              <td><StatusBadge :status="item.label_status" /></td>
              <td><StatusBadge :status="item.training_eligible ? 'active' : 'inactive'" :label="item.training_eligible ? '可训练' : '不可训练'" /><div v-if="item.ineligible_reason" class="cell-subtitle reason">{{ item.ineligible_reason }}</div></td>
              <td><div class="cell-actions"><button class="icon-button" type="button" title="查看与治理" aria-label="查看与治理" @click="openDetail(item)"><AppIcon name="eye" :size="17" /></button><button class="icon-button danger-icon" type="button" title="软删除" aria-label="软删除" :disabled="Boolean(actionBusy)" @click="removeSample(item)"><span v-if="actionBusy === `delete:${sampleId(item)}`" class="spinner" /><AppIcon v-else name="trash" :size="17" /></button></div></td>
            </tr>
          </tbody>
        </table>
      </div>
      <PaginationBar v-if="!listBusy && total" :page="page" :page-size="pageSize" :total="total" :busy="listBusy" @change="changePage" />
    </section>

    <BaseModal :open="detailOpen" :title="detailTitle" :busy="detailBusy || Boolean(actionBusy)" wide @close="detailOpen = false">
      <ErrorNotice :error="detailError" title="样本详情读取失败" compact @retry="refreshDetail" />
      <ErrorNotice :error="actionError" title="样本操作失败" compact />
      <LoadingState v-if="detailBusy" label="正在读取资产、多标签与来源谱系" />

      <div v-else-if="detail && detailMode === 'view'" class="stack detail-content">
        <div class="sample-heading">
          <div><span class="eyebrow">SAMPLE / {{ shortId(detailId) }}</span><h3>{{ primaryLabel(sample) }}</h3><p class="mono">{{ detailId }}</p></div>
          <div class="cluster"><StatusBadge :status="sample.label_status" /><StatusBadge :status="sample.training_eligible ? 'active' : 'inactive'" :label="sample.training_eligible ? '可训练' : '不可训练'" /></div>
        </div>
        <div class="button-row governance-actions">
          <button class="button button-secondary button-small" type="button" @click="beginGovernance"><AppIcon name="edit" :size="15" />PATCH 治理</button>
          <button class="button button-primary button-small" type="button" @click="beginLabels"><AppIcon name="check" :size="15" />PUT labels 确认</button>
          <button class="button button-clay button-small" type="button" @click="beginReject"><AppIcon name="warning" :size="15" />拒绝样本</button>
          <button class="button button-danger button-small" type="button" :disabled="Boolean(actionBusy)" @click="removeSample(sample)"><AppIcon name="trash" :size="15" />软删除</button>
        </div>
        <div v-if="sample.ineligible_reason" class="notice notice-warning"><AppIcon name="warning" :size="18" /><p>不可训练原因：{{ sample.ineligible_reason }}</p></div>

        <section>
          <div class="section-title"><h3>资产</h3><span>{{ assets.length }} 项</span></div>
          <EmptyState v-if="!assets.length" title="未返回资产" description="详情响应中没有可显示的资产记录。" />
          <div v-else class="asset-grid">
            <article v-for="asset in assets" :key="assetId(asset)" class="asset-card">
              <AssetImage :asset-id="assetId(asset)" :alt="`样本 ${shortId(detailId)} 的授权资产`" />
              <dl><div><dt>资产 ID</dt><dd class="mono">{{ assetId(asset) }}</dd></div><div><dt>SHA-256</dt><dd class="mono">{{ asset.sha256 ?? asset.content_sha256 ?? sample.sha256 ?? '—' }}</dd></div><div><dt>类型 / 大小</dt><dd>{{ asset.media_type ?? asset.mime_type ?? '—' }} · {{ asset.byte_size ?? '—' }}</dd></div></dl>
            </article>
          </div>
        </section>

        <section>
          <div class="section-title"><h3>多标签</h3><span>{{ labels.length }} 项</span></div>
          <EmptyState v-if="!labels.length" title="未返回标签关联" description="可通过 PUT labels 提交明确的主标签和多标签。" />
          <div v-else class="table-wrap bordered-table"><table class="data-table"><thead><tr><th>图案</th><th>Pattern ID</th><th>角色</th><th>确认状态</th><th>映射来源</th></tr></thead><tbody><tr v-for="(label, index) in labels" :key="label.id ?? `${label.pattern_id}-${label.label_role}-${index}`"><td><strong>{{ labelPattern(label) }}</strong></td><td class="mono">{{ label.pattern_id ?? label.pattern?.id ?? '—' }}</td><td><span class="tag">{{ label.label_role }}</span></td><td><StatusBadge :status="label.confirmation_status" /></td><td>{{ label.mapping_source || '—' }}</td></tr></tbody></table></div>
        </section>

        <section>
          <div class="section-title"><h3>来源谱系</h3><span>只读</span></div>
          <dl class="definition-list lineage-fields">
            <div><dt>来源</dt><dd>{{ sample.source || '—' }}</dd></div>
            <div><dt>相对路径</dt><dd class="mono">{{ sample.relative_path || '—' }}</dd></div>
            <div><dt>导入批次</dt><dd class="mono">{{ sample.import_batch_id || '—' }}</dd></div>
            <div><dt>来源任务</dt><dd class="mono">{{ sample.source_task_id || '—' }}</dd></div>
            <div><dt>来源 Attempt</dt><dd class="mono">{{ sample.source_attempt_id || '—' }}</dd></div>
            <div><dt>来源资产版本</dt><dd class="mono">{{ sample.source_asset_version_id || '—' }}</dd></div>
            <div><dt>确认人</dt><dd class="mono">{{ sample.confirmed_by || '—' }}</dd></div>
            <div><dt>确认时间</dt><dd>{{ formatDate(sample.confirmed_at) }}</dd></div>
            <div><dt>创建时间</dt><dd>{{ formatDate(sample.created_at) }}</dd></div>
            <div><dt>更新时间</dt><dd>{{ formatDate(sample.updated_at) }}</dd></div>
          </dl>
          <pre v-if="lineage" class="code-block lineage-json">{{ JSON.stringify(lineage, null, 2) }}</pre>
        </section>
      </div>

      <form v-else-if="detail && detailMode === 'governance'" id="governance-form" class="stack" @submit.prevent="saveGovernance">
        <div class="notice"><AppIcon name="info" :size="18" /><p>仅提交实物、拍摄批次、变体、split 与来源字段，空值按 null 清除；不会修改原始资产。</p></div>
        <div class="form-grid">
          <div class="field"><label for="governance-tile">实物编号</label><input id="governance-tile" v-model="governanceForm.physical_tile_id" class="input" :disabled="Boolean(actionBusy)"></div>
          <div class="field"><label for="governance-batch">拍摄批次</label><input id="governance-batch" v-model="governanceForm.capture_batch_id" class="input" :disabled="Boolean(actionBusy)"></div>
          <div class="field"><label for="governance-variant">变体</label><input id="governance-variant" v-model="governanceForm.variant" class="input" :disabled="Boolean(actionBusy)"></div>
          <div class="field"><label for="governance-split">Split</label><select id="governance-split" v-model="governanceForm.split" class="select" :disabled="Boolean(actionBusy)"><option value="">未设置</option><option value="train">train</option><option value="validation">validation</option><option value="test">test</option></select></div>
          <div class="field field-full"><label for="governance-source">来源</label><input id="governance-source" v-model="governanceForm.source" class="input" :disabled="Boolean(actionBusy)" placeholder="受控来源标识"></div>
        </div>
      </form>

      <div v-else-if="detail && detailMode === 'labels'" class="stack">
        <div class="notice"><AppIcon name="info" :size="18" /><p>编辑对象数组后显式提交。必须且只能有一个 primary；确认状态与训练资格以服务端响应为准。</p></div>
        <div class="field"><label for="labels-json">多标签 JSON</label><textarea id="labels-json" v-model="labelsJson" class="textarea code-editor mono" spellcheck="false" :disabled="Boolean(actionBusy)" placeholder='[{"pattern_id":"UUID","label_role":"primary","confirmation_status":"confirmed","mapping_source":"manual"}]' @input="labelsKey = createRequestId()" /><p class="field-hint">每项发送 pattern_id、label_role、confirmation_status，可选 mapping_source。</p></div>
      </div>

      <form v-else-if="detail && detailMode === 'reject'" id="reject-form" class="stack" @submit.prevent="rejectSample">
        <div class="notice notice-warning"><AppIcon name="warning" :size="18" /><p>拒绝会将样本标记为不可用；请提供可审计的真实原因。</p></div>
        <div class="field"><label for="reject-reason">拒绝原因</label><textarea id="reject-reason" v-model="rejectReason" class="textarea" required :disabled="Boolean(actionBusy)" placeholder="说明不可用原因" /></div>
      </form>

      <template #footer>
        <template v-if="detailMode === 'view'"><button class="button button-secondary" type="button" @click="detailOpen = false">关闭</button></template>
        <template v-else-if="detailMode === 'governance'"><button class="button button-secondary" type="button" :disabled="Boolean(actionBusy)" @click="setMode('view')">返回详情</button><button class="button button-primary" type="submit" form="governance-form" :disabled="Boolean(actionBusy)"><span v-if="actionBusy === 'governance'" class="spinner" />保存治理</button></template>
        <template v-else-if="detailMode === 'labels'"><button class="button button-secondary" type="button" :disabled="Boolean(actionBusy)" @click="setMode('view')">返回详情</button><button class="button button-primary" type="button" :disabled="Boolean(actionBusy)" @click="saveLabels"><span v-if="actionBusy === 'labels'" class="spinner" />确认并提交标签</button></template>
        <template v-else><button class="button button-secondary" type="button" :disabled="Boolean(actionBusy)" @click="setMode('view')">返回详情</button><button class="button button-danger" type="submit" form="reject-form" :disabled="Boolean(actionBusy) || !rejectReason.trim()"><span v-if="actionBusy === 'reject'" class="spinner" />确认拒绝</button></template>
      </template>
    </BaseModal>
  </div>
</template>

<style scoped>
.samples-view {
  min-width: 0;
}

.sample-filters .field {
  min-width: 160px;
}

.filter-actions {
  display: flex;
  align-items: center;
  gap: 6px;
}

.name-button {
  padding: 0;
  border: 0;
  background: transparent;
  cursor: pointer;
}

.cell-subtitle {
  max-width: 210px;
  margin-top: 6px;
  color: var(--muted);
  font-size: 10px;
  line-height: 1.5;
  overflow-wrap: anywhere;
}

.cell-subtitle.reason {
  max-width: 180px;
  color: #c69c80;
}

.sample-table {
  min-width: 1100px;
}

.danger-icon {
  color: var(--red);
}

.detail-content > .error-notice,
.samples-view > .error-notice {
  flex-shrink: 0;
}

.sample-heading,
.section-title {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 18px;
}

.sample-heading h3 {
  margin: 0 0 6px;
  font-size: 24px;
}

.sample-heading p {
  margin: 0;
  color: var(--muted);
  font-size: 10px;
  overflow-wrap: anywhere;
}

.governance-actions {
  padding-bottom: 18px;
  border-bottom: 1px solid var(--line-soft);
}

.section-title {
  align-items: center;
  margin-bottom: 12px;
}

.section-title h3 {
  margin: 0;
  font-size: 14px;
}

.section-title span {
  color: var(--muted);
  font-size: 10px;
}

.asset-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 14px;
}

.asset-card {
  min-width: 0;
  overflow: hidden;
  border: 1px solid var(--line);
  border-radius: 10px;
  background: #0a0f18;
}

.asset-card :deep(.asset-image) {
  min-height: 260px;
  border-radius: 0;
}

.asset-card dl {
  display: grid;
  gap: 10px;
  margin: 0;
  padding: 14px;
}

.asset-card dt {
  margin-bottom: 4px;
  color: var(--muted);
  font-size: 9px;
}

.asset-card dd {
  margin: 0;
  color: var(--text-soft);
  font-size: 10px;
  overflow-wrap: anywhere;
}

.bordered-table {
  border: 1px solid var(--line);
  border-radius: 9px;
}

.lineage-fields {
  padding: 16px;
  border: 1px solid var(--line);
  border-radius: 9px;
  background: rgba(130, 144, 255, 0.025);
}

.lineage-json {
  margin-top: 12px;
}

.code-editor {
  min-height: 320px;
  tab-size: 2;
  white-space: pre;
}

@media (max-width: 760px) {
  .sample-filters {
    align-items: stretch;
  }

  .filter-actions {
    width: 100%;
  }

  .filter-actions .button {
    flex: 1;
  }

  .asset-grid {
    grid-template-columns: 1fr;
  }

  .sample-heading {
    flex-direction: column;
  }
}

@media (max-width: 480px) {
  .governance-actions .button {
    width: 100%;
  }
}
</style>