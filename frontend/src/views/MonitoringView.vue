<script setup>
import { computed, onMounted, ref } from 'vue'
import { monitoringApi } from '../api/resources.js'
import { useUiStore } from '../stores/ui.js'
import { formatBytes } from '../utils/format.js'
import { notifySuccess, showError } from '../utils/apiFeedback.js'
import AppIcon from '../components/AppIcon.vue'
import PageHeader from '../components/PageHeader.vue'
import ErrorNotice from '../components/ErrorNotice.vue'
import StatusBadge from '../components/StatusBadge.vue'
import EmptyState from '../components/EmptyState.vue'
import LoadingState from '../components/LoadingState.vue'
import BaseModal from '../components/BaseModal.vue'

const ui = useUiStore()
const overview = ref(null)
const metrics = ref(null)
const overviewBusy = ref(false)
const metricsBusy = ref(false)
const overviewError = ref(null)
const metricsError = ref(null)
const overviewRequestId = ref('')
const metricsRequestId = ref('')
const rawModal = ref('')


async function loadOverview() {
  if (overviewBusy.value) return
  overviewBusy.value = true
  overviewError.value = null
  try {
    const response = await monitoringApi.overview()
    overview.value = response?.data?.overview ?? response?.data ?? null
    overviewRequestId.value = response?.requestId ?? ''
    notifySuccess(ui,'运行摘要已更新', response)
  } catch (error) {
    showError(ui,error, overviewError)
  } finally {
    overviewBusy.value = false
  }
}

async function loadMetrics() {
  if (metricsBusy.value) return
  metricsBusy.value = true
  metricsError.value = null
  try {
    const response = await monitoringApi.metrics()
    metrics.value = response?.data?.metrics ?? response?.data ?? null
    metricsRequestId.value = response?.requestId ?? ''
    notifySuccess(ui,'监控指标请求已完成', response)
  } catch (error) {
    showError(ui,error, metricsError)
  } finally {
    metricsBusy.value = false
  }
}

function refreshAll() {
  loadOverview()
  loadMetrics()
}

function flattenPrimitives(source) {
  const entries = []
  const seen = new WeakSet()
  function walk(value, path) {
    if (value === null || value === undefined) return
    if (['string', 'number', 'boolean'].includes(typeof value)) {
      if (typeof value === 'string' && !value.trim()) return
      entries.push({ path, key: String(path[path.length - 1] ?? 'value'), value })
      return
    }
    if (typeof value !== 'object' || seen.has(value)) return
    seen.add(value)
    if (Array.isArray(value)) {
      value.forEach((item, index) => {
        const label = item && typeof item === 'object' ? item.name ?? item.metric ?? item.stage ?? item.status ?? index + 1 : index + 1
        walk(item, [...path, label])
      })
      return
    }
    Object.entries(value).forEach(([key, item]) => walk(item, [...path, key]))
  }
  walk(source, [])
  return entries
}

function labelOf(entry) {
  return entry.path
    .map(part => String(part).replaceAll('_', ' '))
    .join(' / ')
    .replace(/\bp50\b/gi, 'P50')
    .replace(/\bp95\b/gi, 'P95')
    .replace(/\bp99\b/gi, 'P99')
}

function numberText(value) {
  if (!Number.isFinite(value)) return String(value)
  return new Intl.NumberFormat('zh-CN', { maximumFractionDigits: 4 }).format(value)
}

function displayValue(entry) {
  if (typeof entry.value === 'boolean') return entry.value ? '是' : '否'
  if (typeof entry.value !== 'number') return String(entry.value)
  const key = entry.path.join('.').toLowerCase()
  if (/(byte|bytes)/.test(key)) return formatBytes(entry.value)
  if (/(^|[._])(p50|p95|p99|latency|duration|elapsed|time|avg|max|min)_ms([._]|$)/.test(key) || key.endsWith('_ms')) return `${numberText(entry.value)} ms`
  if (key.endsWith('_seconds') || key.endsWith('_sec')) return `${numberText(entry.value)} s`
  if (key.endsWith('_percent') || key.endsWith('_percentage')) return `${numberText(entry.value)}%`
  return numberText(entry.value)
}

function finiteNumbers(entries) {
  return entries.filter(entry => typeof entry.value === 'number' && Number.isFinite(entry.value))
}

const overviewEntries = computed(() => flattenPrimitives(overview.value))
const metricEntries = computed(() => finiteNumbers(flattenPrimitives(metrics.value)))
const metricFacts = computed(() => flattenPrimitives(metrics.value).filter(entry => typeof entry.value !== 'number').slice(0, 24))
const metricMax = computed(() => Math.max(0, ...metricEntries.value.filter(entry => entry.value > 0).map(entry => entry.value)))

const statusSource = computed(() => {
  const data = overview.value
  const candidates = [
    data?.task_status_counts,
    data?.task_status,
    data?.tasks_by_status,
    data?.tasks?.by_status,
    data?.tasks?.status_counts,
    data?.tasks?.statuses,
    data?.summary?.task_status_counts
  ]
  return candidates.find(value => value && typeof value === 'object') ?? null
})

function actualNumber(value) {
  if (value === null || value === undefined || value === '' || typeof value === 'boolean') return null
  const number = Number(value)
  return Number.isFinite(number) ? number : null
}

const statusEntries = computed(() => {
  const source = statusSource.value
  if (!source) return []
  if (Array.isArray(source)) {
    return source.map((entry, index) => ({
      key: String(entry?.status ?? entry?.name ?? `状态 ${index + 1}`),
      value: actualNumber(entry?.count ?? entry?.value ?? entry?.total)
    })).filter(entry => entry.value !== null)
  }
  return Object.entries(source).map(([key, value]) => ({
    key,
    value: actualNumber(typeof value === 'object' ? value?.count ?? value?.value ?? value?.total : value)
  })).filter(entry => entry.value !== null)
})

const statusMax = computed(() => Math.max(0, ...statusEntries.value.map(entry => entry.value)))

function metricBarWidth(value) {
  if (!Number.isFinite(value) || value <= 0 || metricMax.value <= 0) return 0
  return Math.min(100, value / metricMax.value * 100)
}

function statusBarWidth(value) {
  if (!Number.isFinite(value) || value <= 0 || statusMax.value <= 0) return 0
  return Math.min(100, value / statusMax.value * 100)
}

function pretty(value) {
  if (value === null || value === undefined) return 'null'
  try {
    return JSON.stringify(value, null, 2)
  } catch {
    return String(value)
  }
}

function openRaw(kind) {
  rawModal.value = kind
}

onMounted(refreshAll)
</script>

<template>
  <div class="stack">
    <PageHeader
      eyebrow="RUNTIME OBSERVABILITY"
      title="运行监控"
      description="摘要与指标分别读取 /monitoring/overview 和 /monitoring/metrics；无采集数据时明确留空，不使用演示指标补齐。"
    >
      <template #actions>
        <button class="button button-secondary" type="button" :disabled="overviewBusy" @click="openRaw('overview')"><AppIcon name="eye" :size="17" />摘要原始响应</button>
        <button class="button button-secondary" type="button" :disabled="metricsBusy" @click="openRaw('metrics')"><AppIcon name="eye" :size="17" />指标原始响应</button>
        <button class="button button-primary" type="button" :disabled="overviewBusy || metricsBusy" @click="refreshAll"><AppIcon name="refresh" :size="17" />{{ overviewBusy || metricsBusy ? '刷新中' : '刷新监控' }}</button>
      </template>
    </PageHeader>

    <div class="monitor-note">
      <AppIcon name="info" :size="19" />
      <p>条形长度仅对当前接口返回的非负数值按本页最大值归一化，用于视觉比较；不表示 SLA、阈值或达标状态，原始数值始终保留。</p>
    </div>

    <section class="panel">
      <div class="panel-header">
        <div>
          <h2 class="panel-title"><AppIcon name="grid" :size="19" />运行摘要</h2>
          <p>任务状态、失败、外部积压与存储信息按接口实际字段展开。</p>
        </div>
        <span v-if="overviewRequestId" class="mono request-id">request_id: {{ overviewRequestId }}</span>
      </div>
      <div class="panel-body">
        <ErrorNotice v-if="overviewError" :error="overviewError" title="运行摘要未能载入" compact @retry="loadOverview" />
        <LoadingState v-if="overviewBusy && !overviewEntries.length" label="正在读取运行摘要" />
        <EmptyState
          v-else-if="!overviewEntries.length && !overviewError"
          icon="monitoring"
          title="暂无运行摘要"
          description="overview 接口未返回可展示的摘要字段，页面不会生成任务、失败或存储数据。"
        />
        <div v-else-if="overviewEntries.length" class="stack">
          <div class="summary-grid">
            <article v-for="entry in overviewEntries" :key="entry.path.join('.')" class="summary-item">
              <span class="summary-label">{{ labelOf(entry) || 'value' }}</span>
              <strong :class="{ 'scalar-value': typeof entry.value !== 'number' }">{{ displayValue(entry) }}</strong>
            </article>
          </div>
          <div v-if="statusEntries.length" class="status-chart">
            <div class="section-heading"><h3>任务状态分布</h3><span>接口计数</span></div>
            <div v-for="entry in statusEntries" :key="entry.key" class="chart-row">
              <div class="chart-label"><StatusBadge :status="entry.key" :label="entry.key" /><strong class="mono">{{ numberText(entry.value) }}</strong></div>
              <div class="bar-track" role="img" :aria-label="`${entry.key}: ${entry.value}`"><span class="bar-fill status-fill" :style="{ width: `${statusBarWidth(entry.value)}%` }" /></div>
            </div>
          </div>
        </div>
      </div>
    </section>

    <section class="panel">
      <div class="panel-header">
        <div>
          <h2 class="panel-title"><AppIcon name="monitoring" :size="19" />已采集指标</h2>
          <p>P50、P95、P99、样本数及其他数值按 metrics 返回路径展示，单位仅在字段明确声明时附加。</p>
        </div>
        <span v-if="metricsRequestId" class="mono request-id">request_id: {{ metricsRequestId }}</span>
      </div>
      <div class="panel-body">
        <ErrorNotice v-if="metricsError" :error="metricsError" title="监控指标未能载入" compact @retry="loadMetrics" />
        <LoadingState v-if="metricsBusy && !metricEntries.length" label="正在读取已采集指标" />
        <EmptyState
          v-else-if="!metricEntries.length && !metricsError"
          icon="monitoring"
          title="暂无可展示的数值指标"
          description="metrics 接口当前没有返回 P50、P95 或其他有限数值；这可能表示尚无采集样本，页面不会填入假指标。"
        />
        <div v-else-if="metricEntries.length" class="metrics-chart">
          <div class="section-heading"><h3>数值指标</h3><span>{{ metricEntries.length }} 项实际返回值</span></div>
          <div v-for="entry in metricEntries" :key="entry.path.join('.')" class="metric-row">
            <div class="metric-row-heading">
              <span>{{ labelOf(entry) }}</span>
              <strong class="mono">{{ displayValue(entry) }}</strong>
            </div>
            <div class="bar-track" role="img" :aria-label="`${labelOf(entry)}: ${displayValue(entry)}`"><span class="bar-fill metric-fill" :style="{ width: `${metricBarWidth(entry.value)}%` }" /></div>
          </div>
        </div>
        <dl v-if="metricFacts.length" class="definition-list metric-facts">
          <div v-for="entry in metricFacts" :key="entry.path.join('.')"><dt>{{ labelOf(entry) }}</dt><dd>{{ displayValue(entry) }}</dd></div>
        </dl>
      </div>
    </section>

    <BaseModal :open="rawModal === 'overview'" title="overview 原始响应" description="仅展示最近一次成功请求返回的 data，不包含模拟字段。" wide @close="rawModal = ''">
      <EmptyState v-if="overview === null" icon="monitoring" title="尚无成功响应" description="请先成功调用 overview 接口；失败详情会显示 code 与 request_id。" />
      <pre v-else class="code-block raw-response">{{ pretty(overview) }}</pre>
      <template #footer><button class="button button-secondary" type="button" @click="rawModal = ''">关闭</button></template>
    </BaseModal>

    <BaseModal :open="rawModal === 'metrics'" title="metrics 原始响应" description="仅展示最近一次成功请求返回的 data，空响应不会被替换为演示数据。" wide @close="rawModal = ''">
      <EmptyState v-if="metrics === null" icon="monitoring" title="尚无成功响应" description="请先成功调用 metrics 接口；失败详情会显示 code 与 request_id。" />
      <pre v-else class="code-block raw-response">{{ pretty(metrics) }}</pre>
      <template #footer><button class="button button-secondary" type="button" @click="rawModal = ''">关闭</button></template>
    </BaseModal>
  </div>
</template>

<style scoped>
.button {
  min-height: 44px;
}
.monitor-note {
  display: flex;
  align-items: flex-start;
  gap: 10px;
  padding: 12px 15px;
  color: var(--muted);
  border-left: 2px solid var(--indigo);
  background: rgba(130, 144, 255, 0.035);
  font-size: 11px;
  line-height: 1.7;
}
.monitor-note svg {
  flex: 0 0 auto;
  margin-top: 1px;
  color: var(--indigo);
}
.monitor-note p {
  margin: 0;
}
.request-id {
  max-width: 390px;
  color: var(--muted);
  font-size: 9px;
  overflow-wrap: anywhere;
  text-align: right;
}
.summary-grid {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 12px;
  margin-top: 18px;
}
.summary-item {
  position: relative;
  min-width: 0;
  min-height: 112px;
  padding: 16px;
  overflow: hidden;
  border: 1px solid var(--line);
  border-radius: 10px;
  background: linear-gradient(140deg, rgba(19, 27, 42, 0.88), rgba(10, 15, 24, 0.9));
}
.summary-item::after {
  position: absolute;
  right: -18px;
  bottom: -24px;
  width: 64px;
  height: 64px;
  border: 1px solid rgba(130, 144, 255, 0.1);
  transform: rotate(45deg);
  content: "";
}
.summary-label {
  display: block;
  min-height: 32px;
  color: var(--muted);
  font-size: 10px;
  line-height: 1.55;
  overflow-wrap: anywhere;
}
.summary-item strong {
  display: block;
  margin-top: 12px;
  font-family: "Cascadia Code", Consolas, monospace;
  font-size: 23px;
  font-weight: 520;
  line-height: 1.25;
  overflow-wrap: anywhere;
}
.summary-item strong.scalar-value {
  font-size: 13px;
}
.status-chart,
.metrics-chart {
  padding: 17px;
  border: 1px solid var(--line-soft);
  border-radius: var(--radius);
  background: rgba(8, 12, 19, 0.42);
}
.section-heading {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 16px;
  margin-bottom: 16px;
}
.section-heading h3 {
  margin: 0;
  color: var(--text-soft);
  font-size: 12px;
}
.section-heading span {
  color: var(--muted);
  font-size: 10px;
}
.chart-row + .chart-row,
.metric-row + .metric-row {
  margin-top: 16px;
}
.chart-label,
.metric-row-heading {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 14px;
  margin-bottom: 8px;
}
.metric-row-heading span {
  color: var(--text-soft);
  font-size: 11px;
  overflow-wrap: anywhere;
}
.metric-row-heading strong,
.chart-label > strong {
  flex: 0 0 auto;
  color: var(--text);
  font-size: 11px;
}
.bar-track {
  width: 100%;
  height: 8px;
  overflow: hidden;
  border-radius: 99px;
  background: #080d15;
  box-shadow: inset 0 0 0 1px rgba(52, 67, 94, 0.45);
}
.bar-fill {
  display: block;
  height: 100%;
  border-radius: inherit;
  transition: width 240ms ease;
}
.status-fill {
  background: linear-gradient(90deg, #5265c7, #8290ff);
}
.metric-fill {
  background: linear-gradient(90deg, #416f68, #6fc4a0);
}
.metric-facts {
  margin-top: 22px;
  padding-top: 20px;
  border-top: 1px solid var(--line-soft);
}
.raw-response {
  max-height: 55vh;
}
@media (max-width: 1200px) {
  .summary-grid {
    grid-template-columns: repeat(3, minmax(0, 1fr));
  }
}
@media (max-width: 900px) {
  .summary-grid {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
  .request-id {
    max-width: 260px;
  }
}
@media (max-width: 640px) {
  .summary-grid {
    grid-template-columns: 1fr;
  }
  .request-id {
    max-width: 100%;
    text-align: left;
  }
  .summary-item {
    min-height: 96px;
  }
  .metric-row-heading {
    align-items: flex-start;
    flex-direction: column;
    gap: 6px;
  }
}
</style>