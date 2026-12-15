<script setup>
import { computed, onBeforeUnmount, onMounted, reactive, ref } from 'vue'
import { auditApi } from '../api/resources.js'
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
const emptyFilters = () => ({
  actor_user_id: '',
  resource_type: '',
  resource_id: '',
  action: '',
  result: '',
  request_id: '',
  start_time: '',
  end_time: ''
})
const draft = reactive(emptyFilters())
const applied = reactive(emptyFilters())
const logs = ref([])
const pagination = reactive({ page: 1, pageSize: DEFAULT_PAGE_SIZE, total: 0 })
const busy = ref(false)
const listError = ref(null)
const filterError = ref('')
const selectedLog = ref(null)
const detailOpen = ref(false)
const resultLabels = { success: '成功', denied: '拒绝', failure: '失败' }
let requestVersion = 0

const detailJson = computed(() => selectedLog.value ? JSON.stringify(selectedLog.value, null, 2) : '')

function normalized(value) {
  return value.trim() || undefined
}

function utcTime(value) {
  if (!value) return undefined
  const date = new Date(value)
  return Number.isNaN(date.getTime()) ? value : date.toISOString()
}

function resultStatus(result) {
  return { success: 'active', denied: 'pending', failure: 'disabled' }[result] ?? result
}

function validateFilters() {
  if (draft.start_time && draft.end_time && new Date(draft.start_time) > new Date(draft.end_time)) {
    filterError.value = '起始时间不能晚于结束时间'
    return false
  }
  filterError.value = ''
  return true
}

async function loadAudit(notify = false) {
  const version = ++requestVersion
  busy.value = true
  listError.value = null
  try {
    const response = await auditApi.list({
      page: pagination.page,
      page_size: pagination.pageSize,
      actor_user_id: normalized(applied.actor_user_id),
      resource_type: normalized(applied.resource_type),
      resource_id: normalized(applied.resource_id),
      action: normalized(applied.action),
      result: normalized(applied.result),
      request_id: normalized(applied.request_id),
      start_time: utcTime(applied.start_time),
      end_time: utcTime(applied.end_time)
    })
    if (version !== requestVersion) return
    const result = listOf(response.data)
    logs.value = result.items
    pagination.page = result.page
    pagination.pageSize = result.pageSize
    pagination.total = result.total
    if (notify) ui.notify('审计记录已刷新', 'success')
  } catch (error) {
    if (version !== requestVersion) return
    logs.value = []
    pagination.total = 0
    listError.value = error
  } finally {
    if (version === requestVersion) busy.value = false
  }
}

function applyFilters() {
  if (!validateFilters()) return
  Object.keys(draft).forEach(key => { applied[key] = draft[key].trim() })
  pagination.page = 1
  loadAudit()
}

function clearFilters() {
  Object.assign(draft, emptyFilters())
  Object.assign(applied, emptyFilters())
  filterError.value = ''
  pagination.page = 1
  loadAudit()
}

function changePage(page) {
  if (busy.value || page < 1 || page === pagination.page) return
  pagination.page = page
  loadAudit()
}

function openDetails(log) {
  selectedLog.value = log
  detailOpen.value = true
}

onMounted(() => loadAudit())
onBeforeUnmount(() => { requestVersion += 1 })
</script>

<template>
  <div class="audit-page">
    <PageHeader eyebrow="AUDIT TRAIL" title="审计查询" description="按操作者、资源、动作、结果、请求关联和时间范围检索真实审计记录。">
      <template #actions>
        <button class="button button-secondary" type="button" :disabled="busy" @click="loadAudit(true)">
          <AppIcon name="refresh" :size="17" />
          {{ busy ? '正在刷新' : '刷新' }}
        </button>
      </template>
    </PageHeader>

    <form class="filter-bar audit-filters" @submit.prevent="applyFilters">
      <div class="field">
        <label for="audit-actor">操作者用户 ID</label>
        <input id="audit-actor" v-model="draft.actor_user_id" class="input mono" placeholder="actor_user_id" :disabled="busy" />
      </div>
      <div class="field">
        <label for="audit-resource-type">资源类型</label>
        <input id="audit-resource-type" v-model="draft.resource_type" class="input" placeholder="例如 task" :disabled="busy" />
      </div>
      <div class="field">
        <label for="audit-resource-id">资源 ID</label>
        <input id="audit-resource-id" v-model="draft.resource_id" class="input mono" placeholder="resource_id" :disabled="busy" />
      </div>
      <div class="field">
        <label for="audit-action">动作</label>
        <input id="audit-action" v-model="draft.action" class="input mono" placeholder="action" :disabled="busy" />
      </div>
      <div class="field">
        <label for="audit-result">结果</label>
        <select id="audit-result" v-model="draft.result" class="select" :disabled="busy">
          <option value="">全部结果</option>
          <option value="success">成功</option>
          <option value="denied">拒绝</option>
          <option value="failure">失败</option>
        </select>
      </div>
      <div class="field">
        <label for="audit-request-id">request_id</label>
        <input id="audit-request-id" v-model="draft.request_id" class="input mono" placeholder="请求关联 ID" :disabled="busy" />
      </div>
      <div class="field">
        <label for="audit-start">起始时间</label>
        <input id="audit-start" v-model="draft.start_time" class="input" type="datetime-local" step="1" :disabled="busy" />
      </div>
      <div class="field">
        <label for="audit-end">结束时间</label>
        <input id="audit-end" v-model="draft.end_time" class="input" type="datetime-local" step="1" :disabled="busy" />
      </div>
      <div class="filter-actions">
        <button class="button button-primary" type="submit" :disabled="busy"><AppIcon name="search" :size="16" />应用筛选</button>
        <button class="button button-ghost" type="button" :disabled="busy" @click="clearFilters">清除</button>
      </div>
    </form>
    <p v-if="filterError" class="filter-error" role="alert"><AppIcon name="warning" :size="16" />{{ filterError }}</p>

    <section class="panel audit-panel" :aria-busy="busy">
      <div class="panel-header">
        <div>
          <h2 class="panel-title"><AppIcon name="audit" :size="18" />审计记录</h2>
          <p>时间筛选会转换为 UTC RFC 3339，共 {{ pagination.total }} 条结果</p>
        </div>
      </div>
      <LoadingState v-if="busy" label="正在读取审计记录" />
      <ErrorNotice v-else-if="listError" class="panel-error" :error="listError" title="审计记录未能载入" @retry="loadAudit()" />
      <EmptyState v-else-if="!logs.length" icon="audit" title="没有匹配的审计记录" description="请调整操作者、资源、结果或时间范围后重新查询。">
        <button class="button button-secondary" type="button" @click="clearFilters">清除筛选</button>
      </EmptyState>
      <div v-else class="table-wrap">
        <table class="data-table audit-table">
          <thead>
            <tr>
              <th>发生时间</th>
              <th>操作者</th>
              <th>动作</th>
              <th>资源</th>
              <th>结果</th>
              <th>request_id</th>
              <th><span class="sr-only">详情</span></th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="log in logs" :key="log.id ?? log.request_id">
              <td class="time-cell">{{ formatDate(log.occurred_at) }}</td>
              <td>
                <div class="audit-entity">
                  <span class="mono identifier">{{ log.actor_user_id ?? '—' }}</span>
                  <small>{{ roleLabels[log.actor_role_snapshot] ?? log.actor_role_snapshot ?? '—' }}</small>
                </div>
              </td>
              <td><strong class="mono action-name">{{ log.action ?? '—' }}</strong></td>
              <td>
                <div class="audit-entity">
                  <span>{{ log.resource_type ?? '—' }}</span>
                  <small class="mono identifier">{{ log.resource_id ?? '—' }}</small>
                </div>
              </td>
              <td>
                <div class="audit-entity">
                  <StatusBadge :status="resultStatus(log.result)" :label="resultLabels[log.result] ?? log.result" />
                  <small v-if="log.error_code" class="mono error-code">{{ log.error_code }}</small>
                </div>
              </td>
              <td><span class="mono identifier request-id">{{ log.request_id ?? '—' }}</span></td>
              <td>
                <div class="cell-actions">
                  <button class="button button-secondary button-small" type="button" @click="openDetails(log)"><AppIcon name="eye" :size="15" />JSON</button>
                </div>
              </td>
            </tr>
          </tbody>
        </table>
      </div>
      <PaginationBar v-if="!listError && logs.length" :page="pagination.page" :page-size="pagination.pageSize" :total="pagination.total" :busy="busy" @change="changePage" />
    </section>

    <BaseModal :open="detailOpen" title="审计详情 JSON" :description="selectedLog?.action ?? ''" wide @close="detailOpen = false">
      <div v-if="selectedLog" class="stack">
        <dl class="definition-list">
          <div><dt>记录 ID</dt><dd class="mono">{{ selectedLog.id ?? '—' }}</dd></div>
          <div><dt>发生时间</dt><dd>{{ formatDate(selectedLog.occurred_at) }}</dd></div>
          <div><dt>request_id</dt><dd class="mono">{{ selectedLog.request_id ?? '—' }}</dd></div>
          <div><dt>结果</dt><dd>{{ resultLabels[selectedLog.result] ?? selectedLog.result ?? '—' }}</dd></div>
        </dl>
        <pre class="code-block audit-json">{{ detailJson }}</pre>
      </div>
    </BaseModal>
  </div>
</template>

<style scoped>
.audit-page {
  display: flex;
  flex-direction: column;
  gap: 18px;
}

.audit-page :deep(.page-header) {
  margin-bottom: 6px;
}

.audit-filters {
  display: grid;
  grid-template-columns: repeat(4, minmax(150px, 1fr));
  align-items: end;
}

.audit-filters .field {
  min-width: 0;
}

.filter-actions {
  display: flex;
  grid-column: 1 / -1;
  flex-wrap: wrap;
  justify-content: flex-end;
  gap: 10px;
}

.filter-error {
  display: flex;
  align-items: center;
  gap: 8px;
  margin: -6px 0 0;
  color: var(--red);
  font-size: 12px;
}

.audit-panel {
  overflow: hidden;
}

.audit-table {
  min-width: 1180px;
}

.panel-error {
  margin: 18px;
}

.audit-entity {
  display: flex;
  min-width: 0;
  flex-direction: column;
  align-items: flex-start;
  gap: 5px;
}

.audit-entity small {
  color: var(--muted);
  font-size: 10px;
}

.identifier {
  overflow-wrap: anywhere;
  word-break: break-all;
}

.time-cell {
  min-width: 135px;
  white-space: nowrap;
}

.action-name {
  display: inline-block;
  max-width: 220px;
  overflow-wrap: anywhere;
}

.request-id {
  display: inline-block;
  max-width: 230px;
  font-size: 10px;
}

.error-code {
  color: var(--red) !important;
}

.audit-json {
  max-height: 52vh;
}

@media (max-width: 1200px) {
  .audit-filters {
    grid-template-columns: repeat(3, minmax(150px, 1fr));
  }
}

@media (max-width: 900px) {
  .audit-filters {
    grid-template-columns: repeat(2, minmax(150px, 1fr));
  }
}

@media (max-width: 640px) {
  .audit-filters {
    grid-template-columns: 1fr;
  }

  .filter-actions {
    justify-content: stretch;
  }

  .filter-actions .button {
    flex: 1;
  }
}
</style>