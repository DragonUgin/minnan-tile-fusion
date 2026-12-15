<script setup>
import { computed, onMounted, ref } from 'vue'
import { reviewApi, tasksApi } from '../api/resources.js'
import { useAuthStore } from '../stores/auth.js'
import { listOf, roleLabels } from '../utils/format.js'
import AppIcon from '../components/AppIcon.vue'
import PageHeader from '../components/PageHeader.vue'
import ErrorNotice from '../components/ErrorNotice.vue'
import LoadingState from '../components/LoadingState.vue'
import TaskTable from '../components/TaskTable.vue'
import UploadPanel from '../components/UploadPanel.vue'

const auth = useAuthStore()
const loading = ref(true)
const errors = ref([])
const tasks = ref([])
const total = ref(null)
const queueTotal = ref(null)
const currentPageCompleted = ref(null)
const currentPageActive = ref(null)
const refreshedAt = ref(null)
const firstName = computed(() => auth.user?.display_name ?? auth.user?.username ?? '档案用户')

async function load() {
  loading.value = true
  errors.value = []
  const requests = [tasksApi.list({ page: 1, page_size: 8 })]
  if (auth.canReview) requests.push(reviewApi.queue({ page: 1, page_size: 1 }))
  const results = await Promise.allSettled(requests)
  if (results[0].status === 'fulfilled') {
    const list = listOf(results[0].value.data)
    tasks.value = list.items
    total.value = list.total
    currentPageCompleted.value = list.items.filter(item => item.status === 'COMPLETED').length
    currentPageActive.value = list.items.filter(item => ['UPLOADED', 'RECOGNIZING', 'RECOGNIZING_REVISION', 'REVIEWING'].includes(item.status)).length
  } else errors.value.push(results[0].reason)
  if (auth.canReview && results[1]) {
    if (results[1].status === 'fulfilled') queueTotal.value = listOf(results[1].value.data).total
    else errors.value.push(results[1].reason)
  }
  refreshedAt.value = new Date()
  loading.value = false
}

onMounted(load)
</script>

<template>
  <div class="stack dashboard-page">
    <PageHeader eyebrow="ARCHIVE OVERVIEW" :title="`${firstName}，欢迎回来`" :description="`${roleLabels[auth.role]}工作区 · 仅展示本人或当前授权范围内的真实任务数据`">
      <template #actions><button class="button button-secondary" type="button" :disabled="loading" @click="load"><AppIcon name="refresh" :size="16" />刷新数据</button><RouterLink v-if="auth.canReview" class="button button-primary" :to="{ name: 'review-queue' }"><AppIcon name="review" :size="16" />进入复核队列</RouterLink><a v-else class="button button-primary" href="#quick-upload"><AppIcon name="upload" :size="16" />上传花砖</a></template>
    </PageHeader>
    <ErrorNotice v-for="(error, index) in errors" :key="index" :error="error" title="部分总览数据未能载入" compact retryable @retry="load" />
    <div class="metric-grid">
      <div class="metric-card"><div class="metric-label"><span>{{ auth.isAdmin ? '全部任务' : auth.isReviewer ? '授权任务' : '我的任务' }}</span><AppIcon name="tasks" :size="18" /></div><strong class="metric-value">{{ total ?? '—' }}</strong><span class="metric-note">来自任务分页总数</span></div>
      <div class="metric-card"><div class="metric-label"><span>{{ auth.canReview ? '待复核队列' : '当前页处理中' }}</span><AppIcon name="review" :size="18" /></div><strong class="metric-value">{{ auth.canReview ? (queueTotal ?? '—') : (currentPageActive ?? '—') }}</strong><span class="metric-note">{{ auth.canReview ? '仅 assigned 队列 / admin 全览' : '最近任务页内统计' }}</span></div>
      <div class="metric-card"><div class="metric-label"><span>当前页已完成</span><AppIcon name="check" :size="18" /></div><strong class="metric-value">{{ currentPageCompleted ?? '—' }}</strong><span class="metric-note">不代表全局完成量</span></div>
      <div class="metric-card"><div class="metric-label"><span>最终确认原则</span><AppIcon name="lock" :size="18" /></div><strong class="metric-value metric-text">100% 人工</strong><span class="metric-note">须人工确认</span></div>
    </div>
    <div v-if="!auth.isReviewer" id="quick-upload"><UploadPanel @created="load" /></div>
    <section class="panel">
      <div class="panel-header"><div><div class="panel-title"><AppIcon name="tasks" :size="18" /><h2>最近任务</h2></div><p>{{ refreshedAt ? `本次刷新 ${refreshedAt.toLocaleTimeString('zh-CN', { hour12: false })}` : '等待首次数据返回' }}</p></div><RouterLink class="button button-secondary button-small" :to="{ name: 'tasks' }">查看全部<AppIcon name="arrow" :size="14" /></RouterLink></div>
      <LoadingState v-if="loading" />
      <TaskTable v-else :items="tasks" :review-mode="auth.canReview" empty-title="还没有可见任务" empty-description="普通用户可上传一块完整花砖；复核任务需由管理员分派。" />
    </section>
  </div>
</template>

<style scoped>
.metric-text { font-family: inherit; font-size: 21px; letter-spacing: -.02em; }
#quick-upload { scroll-margin-top: 20px; }
</style>