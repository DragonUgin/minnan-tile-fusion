<script setup>
import { computed, onMounted, reactive, ref } from 'vue'
import { patternsApi } from '../api/resources.js'
import { DEFAULT_PAGE_SIZE } from '../constants.js'
import { useAuthStore } from '../stores/auth.js'
import { useUiStore } from '../stores/ui.js'
import { formatDate, listOf, shortId } from '../utils/format.js'
import AppIcon from '../components/AppIcon.vue'
import BaseModal from '../components/BaseModal.vue'
import EmptyState from '../components/EmptyState.vue'
import ErrorNotice from '../components/ErrorNotice.vue'
import LoadingState from '../components/LoadingState.vue'
import PageHeader from '../components/PageHeader.vue'
import PaginationBar from '../components/PaginationBar.vue'
import StatusBadge from '../components/StatusBadge.vue'

const auth = useAuthStore()
const ui = useUiStore()
const rows = ref([])
const page = ref(1)
const pageSize = ref(DEFAULT_PAGE_SIZE)
const total = ref(0)
const listBusy = ref(false)
const listError = ref(null)
const filterDraft = reactive({ search: '', status: '' })
const filters = reactive({ search: '', status: '' })
const editorOpen = ref(false)
const editorBusy = ref(false)
const editorError = ref(null)
const editingId = ref('')
const editorForm = reactive({ code: '', name: '', description: '', status: 'active' })
const detailOpen = ref(false)
const detailBusy = ref(false)
const detailError = ref(null)
const detail = ref(null)
const aliases = ref([])
const aliasPage = ref(1)
const aliasPageSize = ref(DEFAULT_PAGE_SIZE)
const aliasTotal = ref(0)
const aliasBusy = ref(false)
const aliasError = ref(null)
const aliasActionBusy = ref('')
const aliasForm = reactive({ alias: '', source: '' })
const deleteBusy = ref('')

const editorTitle = computed(() => editingId.value ? '编辑图案' : '新建图案')
const detailId = computed(() => patternId(detail.value))
const statistics = computed(() => {
  const source = detail.value?.statistics ?? detail.value?.stats ?? {}
  return Object.entries(source).filter(([, value]) => value === null || ['string', 'number', 'boolean'].includes(typeof value))
})

function patternId(pattern) {
  return pattern?.pattern_id ?? pattern?.id ?? ''
}

function statusLabel(status) {
  if (status === 'active') return '启用'
  if (status === 'inactive') return '停用'
  return status
}

async function loadPatterns() {
  listBusy.value = true
  listError.value = null
  try {
    const response = await patternsApi.list({
      page: page.value,
      page_size: pageSize.value,
      search: filters.search || undefined,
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
  filters.search = filterDraft.search.trim()
  filters.status = filterDraft.status
  page.value = 1
  loadPatterns()
}

function resetFilters() {
  filterDraft.search = ''
  filterDraft.status = ''
  applyFilters()
}

function changePage(value) {
  page.value = value
  loadPatterns()
}

function openCreate() {
  editingId.value = ''
  Object.assign(editorForm, { code: '', name: '', description: '', status: 'active' })
  editorError.value = null
  editorOpen.value = true
}

function openEdit(pattern) {
  editingId.value = patternId(pattern)
  Object.assign(editorForm, {
    code: pattern.code ?? '',
    name: pattern.name ?? '',
    description: pattern.description ?? '',
    status: pattern.status ?? 'active'
  })
  editorError.value = null
  editorOpen.value = true
}

async function savePattern() {
  editorBusy.value = true
  editorError.value = null
  const description = editorForm.description.trim()
  try {
    if (editingId.value) {
      await patternsApi.update(editingId.value, {
        name: editorForm.name.trim(),
        description: description || null,
        status: editorForm.status
      })
      ui.notify('图案已更新', 'success')
    } else {
      await patternsApi.create({
        code: editorForm.code.trim(),
        name: editorForm.name.trim(),
        description: description || null,
        status: editorForm.status
      })
      ui.notify('图案已创建', 'success')
    }
    editorOpen.value = false
    await loadPatterns()
    if (detailOpen.value && detailId.value === editingId.value) await loadDetail(editingId.value)
  } catch (error) {
    editorError.value = error
    ui.notifyError(error)
  } finally {
    editorBusy.value = false
  }
}

async function openDetail(pattern) {
  detail.value = null
  aliases.value = []
  detailError.value = null
  aliasError.value = null
  detailOpen.value = true
  const id = patternId(pattern)
  await Promise.all([loadDetail(id), loadAliases(id, 1)])
}

async function loadDetail(id = detailId.value) {
  if (!id) return
  detailBusy.value = true
  detailError.value = null
  try {
    const response = await patternsApi.get(id)
    detail.value = response.data?.pattern ? { ...response.data, ...response.data.pattern } : response.data
  } catch (error) {
    detailError.value = error
  } finally {
    detailBusy.value = false
  }
}

async function loadAliases(id = detailId.value, targetPage = aliasPage.value) {
  if (!id) return
  aliasBusy.value = true
  aliasError.value = null
  try {
    const response = await patternsApi.aliases(id, { page: targetPage, page_size: aliasPageSize.value })
    const result = listOf(response.data)
    aliases.value = result.items
    aliasPage.value = result.page
    aliasPageSize.value = result.pageSize
    aliasTotal.value = result.total
  } catch (error) {
    aliasError.value = error
  } finally {
    aliasBusy.value = false
  }
}

async function addAlias() {
  if (!detailId.value || !aliasForm.alias.trim()) return
  aliasActionBusy.value = 'add'
  aliasError.value = null
  try {
    await patternsApi.addAlias(detailId.value, {
      alias: aliasForm.alias.trim(),
      source: aliasForm.source.trim() || null
    })
    aliasForm.alias = ''
    aliasForm.source = ''
    ui.notify('别名已添加', 'success')
    await loadAliases(detailId.value, aliasPage.value)
  } catch (error) {
    aliasError.value = error
    ui.notifyError(error)
  } finally {
    aliasActionBusy.value = ''
  }
}

async function removeAlias(alias) {
  const id = alias.alias_id ?? alias.id
  if (!id || !window.confirm(`确定软删除别名“${alias.alias}”吗？`)) return
  aliasActionBusy.value = id
  aliasError.value = null
  try {
    await patternsApi.removeAlias(id)
    ui.notify('别名已软删除', 'success')
    const targetPage = aliases.value.length === 1 && aliasPage.value > 1 ? aliasPage.value - 1 : aliasPage.value
    await loadAliases(detailId.value, targetPage)
  } catch (error) {
    aliasError.value = error
    ui.notifyError(error)
  } finally {
    aliasActionBusy.value = ''
  }
}

async function removePattern(pattern) {
  const id = patternId(pattern)
  if (!id || !window.confirm(`确定软删除图案“${pattern.name}”吗？历史引用会保留。`)) return
  deleteBusy.value = id
  listError.value = null
  detailError.value = null
  try {
    await patternsApi.remove(id)
    ui.notify('图案已软删除', 'success')
    if (detailId.value === id) detailOpen.value = false
    const targetPage = rows.value.length === 1 && page.value > 1 ? page.value - 1 : page.value
    page.value = targetPage
    await loadPatterns()
  } catch (error) {
    if (detailOpen.value) detailError.value = error
    else listError.value = error
    ui.notifyError(error)
  } finally {
    deleteBusy.value = ''
  }
}

onMounted(loadPatterns)
</script>

<template>
  <div class="stack patterns-view">
    <PageHeader
      eyebrow="CONTROLLED VOCABULARY"
      title="图案与别名"
      description="读取服务端图案档案与无歧义别名。管理员维护受控词表，复核员可读取用于改类与复核。"
    >
      <template #actions>
        <button class="button button-secondary" type="button" :disabled="listBusy" @click="loadPatterns">
          <AppIcon name="refresh" :size="17" />刷新
        </button>
        <button v-if="auth.isAdmin" class="button button-primary" type="button" @click="openCreate">
          <AppIcon name="plus" :size="17" />新建图案
        </button>
      </template>
    </PageHeader>

    <form class="filter-bar" @submit.prevent="applyFilters">
      <div class="field field-search">
        <label for="pattern-search">编码或名称</label>
        <div class="search-input">
          <AppIcon name="search" :size="17" />
          <input id="pattern-search" v-model="filterDraft.search" class="input" placeholder="搜索服务端图案档案">
        </div>
      </div>
      <div class="field">
        <label for="pattern-status">状态</label>
        <select id="pattern-status" v-model="filterDraft.status" class="select">
          <option value="">全部状态</option>
          <option value="active">启用</option>
          <option value="inactive">停用</option>
        </select>
      </div>
      <button class="button button-primary" type="submit" :disabled="listBusy">应用筛选</button>
      <button class="button button-ghost" type="button" :disabled="listBusy" @click="resetFilters">重置</button>
    </form>

    <ErrorNotice :error="listError" @retry="loadPatterns" />

    <section class="panel">
      <div class="panel-header">
        <div>
          <h2 class="panel-title"><AppIcon name="patterns" :size="18" />图案档案</h2>
          <p>所有记录、统计与状态均来自 API，软删除不会清除历史引用。</p>
        </div>
        <span class="tag">{{ total }} 条</span>
      </div>
      <LoadingState v-if="listBusy" label="正在读取图案档案" />
      <EmptyState v-else-if="!rows.length" icon="patterns" title="没有匹配的图案" description="调整筛选条件，或由管理员新建图案。" />
      <div v-else class="table-wrap">
        <table class="data-table">
          <thead>
            <tr><th>图案</th><th>编码</th><th>状态</th><th>更新时间</th><th><span class="sr-only">操作</span></th></tr>
          </thead>
          <tbody>
            <tr v-for="pattern in rows" :key="patternId(pattern)">
              <td>
                <button class="table-link name-button" type="button" @click="openDetail(pattern)">
                  <strong>{{ pattern.name }}</strong><AppIcon name="arrow" :size="14" />
                </button>
                <div v-if="pattern.description" class="cell-subtitle truncate">{{ pattern.description }}</div>
              </td>
              <td><code class="record-code">{{ pattern.code }}</code></td>
              <td><StatusBadge :status="pattern.status" :label="statusLabel(pattern.status)" /></td>
              <td>{{ formatDate(pattern.updated_at ?? pattern.created_at) }}</td>
              <td>
                <div class="cell-actions">
                  <button class="icon-button" type="button" title="查看详情" aria-label="查看详情" @click="openDetail(pattern)"><AppIcon name="eye" :size="17" /></button>
                  <button v-if="auth.isAdmin" class="icon-button" type="button" title="编辑" aria-label="编辑" @click="openEdit(pattern)"><AppIcon name="edit" :size="17" /></button>
                  <button v-if="auth.isAdmin" class="icon-button danger-icon" type="button" title="软删除" aria-label="软删除" :disabled="deleteBusy === patternId(pattern)" @click="removePattern(pattern)">
                    <span v-if="deleteBusy === patternId(pattern)" class="spinner" />
                    <AppIcon v-else name="trash" :size="17" />
                  </button>
                </div>
              </td>
            </tr>
          </tbody>
        </table>
      </div>
      <PaginationBar v-if="!listBusy && total" :page="page" :page-size="pageSize" :total="total" :busy="listBusy" @change="changePage" />
    </section>

    <BaseModal :open="editorOpen" :title="editorTitle" :busy="editorBusy" description="编码创建后保留为历史引用键；编辑仅修改名称、说明与状态。" @close="editorOpen = false">
      <form id="pattern-editor" class="form-grid" @submit.prevent="savePattern">
        <ErrorNotice class="field-full" :error="editorError" title="图案保存失败" compact />
        <div class="field">
          <label for="editor-code">图案编码</label>
          <input id="editor-code" v-model="editorForm.code" class="input mono" required :disabled="Boolean(editingId) || editorBusy" placeholder="永久唯一的 pattern code">
        </div>
        <div class="field">
          <label for="editor-status">状态</label>
          <select id="editor-status" v-model="editorForm.status" class="select" :disabled="editorBusy">
            <option value="active">启用</option>
            <option value="inactive">停用</option>
          </select>
        </div>
        <div class="field field-full">
          <label for="editor-name">名称</label>
          <input id="editor-name" v-model="editorForm.name" class="input" required :disabled="editorBusy" placeholder="图案名称">
        </div>
        <div class="field field-full">
          <label for="editor-description">说明</label>
          <textarea id="editor-description" v-model="editorForm.description" class="textarea" :disabled="editorBusy" placeholder="图案语义、辨识要点或治理说明" />
        </div>
      </form>
      <template #footer>
        <button class="button button-secondary" type="button" :disabled="editorBusy" @click="editorOpen = false">取消</button>
        <button class="button button-primary" type="submit" form="pattern-editor" :disabled="editorBusy">
          <span v-if="editorBusy" class="spinner" />{{ editorBusy ? '正在保存' : '保存图案' }}
        </button>
      </template>
    </BaseModal>

    <BaseModal :open="detailOpen" title="图案详情" :busy="detailBusy" wide @close="detailOpen = false">
      <div class="detail-actions">
        <StatusBadge v-if="detail" :status="detail.status" :label="statusLabel(detail.status)" />
        <div class="button-row">
          <button v-if="auth.isAdmin && detail" class="button button-secondary button-small" type="button" @click="openEdit(detail)"><AppIcon name="edit" :size="15" />编辑</button>
          <button v-if="auth.isAdmin && detail" class="button button-danger button-small" type="button" :disabled="deleteBusy === detailId" @click="removePattern(detail)"><AppIcon name="trash" :size="15" />软删除</button>
        </div>
      </div>
      <ErrorNotice :error="detailError" title="图案详情读取失败" compact @retry="loadDetail()" />
      <LoadingState v-if="detailBusy" label="正在读取图案详情" />
      <div v-else-if="detail" class="stack">
        <div>
          <span class="eyebrow">{{ detail.code }}</span>
          <h3 class="detail-title">{{ detail.name }}</h3>
          <p class="detail-description">{{ detail.description || '未提供图案说明。' }}</p>
        </div>
        <dl class="definition-list">
          <div><dt>图案 ID</dt><dd class="mono">{{ detailId }}</dd></div>
          <div><dt>编码</dt><dd class="mono">{{ detail.code }}</dd></div>
          <div><dt>创建时间</dt><dd>{{ formatDate(detail.created_at) }}</dd></div>
          <div><dt>更新时间</dt><dd>{{ formatDate(detail.updated_at) }}</dd></div>
          <div v-if="detail.deleted_at"><dt>软删除时间</dt><dd>{{ formatDate(detail.deleted_at) }}</dd></div>
        </dl>
        <div v-if="statistics.length" class="stats-grid">
          <div v-for="([key, value]) in statistics" :key="key" class="stat-item">
            <span>{{ key }}</span><strong>{{ value ?? '—' }}</strong>
          </div>
        </div>
        <section class="alias-section">
          <div class="section-heading">
            <div><h3>别名</h3><p>别名用于导入时的唯一解析，不使用本地猜测映射。</p></div>
            <button class="icon-button" type="button" title="刷新别名" aria-label="刷新别名" :disabled="aliasBusy" @click="loadAliases()"><AppIcon name="refresh" :size="16" /></button>
          </div>
          <form v-if="auth.isAdmin" class="alias-form" @submit.prevent="addAlias">
            <div class="field"><label for="alias-value">新增别名</label><input id="alias-value" v-model="aliasForm.alias" class="input" required :disabled="Boolean(aliasActionBusy)" placeholder="无歧义别名"></div>
            <div class="field"><label for="alias-source">来源</label><input id="alias-source" v-model="aliasForm.source" class="input" :disabled="Boolean(aliasActionBusy)" placeholder="可选来源说明"></div>
            <button class="button button-primary" type="submit" :disabled="Boolean(aliasActionBusy) || aliasBusy"><span v-if="aliasActionBusy === 'add'" class="spinner" />添加别名</button>
          </form>
          <ErrorNotice :error="aliasError" title="别名操作失败" compact @retry="loadAliases()" />
          <div v-if="aliasBusy" class="alias-loading"><LoadingState label="正在读取别名" /></div>
          <EmptyState v-else-if="!aliases.length" title="暂无别名" description="该图案尚未配置别名。" />
          <div v-else class="alias-list">
            <div v-for="alias in aliases" :key="alias.alias_id ?? alias.id" class="alias-row">
              <div><strong>{{ alias.alias }}</strong><span class="mono">{{ shortId(alias.alias_id ?? alias.id) }}</span></div>
              <div><span>{{ alias.source || '未注明来源' }}</span><small>{{ formatDate(alias.created_at) }}</small></div>
              <button v-if="auth.isAdmin" class="icon-button danger-icon" type="button" title="软删除别名" aria-label="软删除别名" :disabled="Boolean(aliasActionBusy)" @click="removeAlias(alias)">
                <span v-if="aliasActionBusy === (alias.alias_id ?? alias.id)" class="spinner" /><AppIcon v-else name="trash" :size="16" />
              </button>
            </div>
          </div>
          <PaginationBar v-if="aliasTotal > aliasPageSize" :page="aliasPage" :page-size="aliasPageSize" :total="aliasTotal" :busy="aliasBusy" @change="value => loadAliases(detailId, value)" />
        </section>
      </div>
    </BaseModal>
  </div>
</template>

<style scoped>
.patterns-view {
  min-width: 0;
}

.name-button {
  max-width: 100%;
  padding: 0;
  border: 0;
  background: transparent;
  cursor: pointer;
  text-align: left;
}

.cell-subtitle {
  max-width: 360px;
  margin-top: 6px;
  color: var(--muted);
  font-size: 11px;
}

.record-code {
  color: #bdc7ff;
  font-family: "Cascadia Code", Consolas, monospace;
  font-size: 11px;
}

.danger-icon {
  color: var(--red);
}

.detail-actions,
.section-heading {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 16px;
  margin-bottom: 18px;
}

.detail-title {
  margin-bottom: 9px;
  font-size: 24px;
}

.detail-description {
  margin: 0;
  color: var(--text-soft);
  font-size: 13px;
  line-height: 1.8;
  white-space: pre-wrap;
}

.stats-grid {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 10px;
}

.stat-item {
  min-width: 0;
  padding: 14px;
  border: 1px solid var(--line);
  border-radius: 9px;
  background: rgba(130, 144, 255, 0.035);
}

.stat-item span,
.stat-item strong {
  display: block;
  overflow-wrap: anywhere;
}

.stat-item span {
  margin-bottom: 7px;
  color: var(--muted);
  font-size: 10px;
}

.stat-item strong {
  font-family: "Cascadia Code", Consolas, monospace;
  font-size: 17px;
  font-weight: 500;
}

.alias-section {
  overflow: hidden;
  border: 1px solid var(--line);
  border-radius: 11px;
}

.section-heading {
  margin: 0;
  padding: 16px 18px;
  border-bottom: 1px solid var(--line-soft);
}

.section-heading h3 {
  margin: 0 0 5px;
  font-size: 14px;
}

.section-heading p {
  margin: 0;
  color: var(--muted);
  font-size: 11px;
}

.alias-form {
  display: grid;
  grid-template-columns: minmax(0, 1.3fr) minmax(0, 1fr) auto;
  align-items: end;
  gap: 12px;
  padding: 16px 18px;
  border-bottom: 1px solid var(--line-soft);
  background: rgba(130, 144, 255, 0.025);
}

.alias-section > .error-notice {
  margin: 14px 18px;
}

.alias-list {
  padding: 0 18px;
}

.alias-row {
  display: grid;
  grid-template-columns: minmax(0, 1.2fr) minmax(0, 1fr) 44px;
  align-items: center;
  gap: 16px;
  padding: 14px 0;
  border-bottom: 1px solid var(--line-soft);
}

.alias-row:last-child {
  border-bottom: 0;
}

.alias-row > div {
  display: flex;
  min-width: 0;
  flex-direction: column;
  gap: 5px;
}

.alias-row strong {
  font-size: 13px;
}

.alias-row span,
.alias-row small {
  color: var(--muted);
  font-size: 10px;
}

.alias-loading :deep(.loading-state),
.alias-section :deep(.empty-state) {
  min-height: 120px;
}

.alias-section > .pagination {
  border-top: 1px solid var(--line-soft);
}

@media (max-width: 760px) {
  .stats-grid {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }

  .alias-form {
    grid-template-columns: 1fr;
  }

  .alias-row {
    grid-template-columns: minmax(0, 1fr) 44px;
  }

  .alias-row > div:nth-child(2) {
    grid-column: 1;
    grid-row: 2;
  }

  .alias-row > button {
    grid-column: 2;
    grid-row: 1 / 3;
  }
}

@media (max-width: 480px) {
  .detail-actions {
    align-items: flex-start;
    flex-direction: column;
  }

  .stats-grid {
    grid-template-columns: 1fr;
  }
}
</style>