<script setup>
import { onMounted, reactive, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import { reviewApi, tasksApi } from '../api/resources.js'
import { DEFAULT_PAGE_SIZE } from '../constants.js'
import { useAuthStore } from '../stores/auth.js'
import { useUiStore } from '../stores/ui.js'
import { listOf, statusLabels } from '../utils/format.js'
import PageHeader from '../components/PageHeader.vue'
import ErrorNotice from '../components/ErrorNotice.vue'
import LoadingState from '../components/LoadingState.vue'
import TaskTable from '../components/TaskTable.vue'
import PaginationBar from '../components/PaginationBar.vue'
import AppIcon from '../components/AppIcon.vue'

const auth = useAuthStore()
const ui = useUiStore()
const router = useRouter()
const items = ref([])
const loading = ref(true)
const actionId = ref('')
const error = ref(null)
const filters = reactive({ status: '', priority: '', page: 1, page_size: DEFAULT_PAGE_SIZE })
const total = ref(0)

async function load() {
  loading.value = true
  error.value = null
  try {
    const response = await reviewApi.queue({ ...filters, priority: filters.priority || undefined })
    const list = listOf(response.data)
    items.value = list.items
    total.value = list.total
    filters.page = list.page
  } catch (reason) {
    error.value = reason
    items.value = []
  } finally {
    loading.value = false
  }
}

async function start(task) {
  const id = task.task_id ?? task.id
  actionId.value = id
  error.value = null
  try {
    await reviewApi.start(id, { expected_lock_version: task.lock_version })
    await router.push({ name: 'review-workspace', params: { taskId: id } })
  } catch (reason) {
    error.value = reason
    if (reason.status === 409) await load()
  } finally {
    actionId.value = ''
  }
}

async function release(task) {
  const id = task.task_id ?? task.id
  actionId.value = id
  error.value = null
  try {
    const response = await tasksApi.release(id, { expected_lock_version: task.lock_version })
    ui.notify('任务已释放回复核队列', 'success', `request_id: ${response.requestId}`)
    await load()
  } catch (reason) {
    error.value = reason
  } finally {
    actionId.value = ''
  }
}

function idOf(task) {
  return task.task_id ?? task.id
}

watch(() => filters.page, load)
onMounted(load)
</script>

<template>
  <div class="stack">
    <PageHeader eyebrow="HUMAN REVIEW QUEUE" title="人工复核队列" :description="auth.isReviewer ? '仅显示 assigned 给当前复核员的任务；开始与释放均校验任务锁版本。' : '管理员可查看全部复核队列并处理授权任务。'">
      <template #actions><button class="button button-secondary" type="button" :disabled="loading" @click="load"><AppIcon name="refresh" :size="16" />刷新队列</button></template>
    </PageHeader>
    <div class="notice"><AppIcon name="info" :size="17" /><p>Top-K 与 gate_passed 仅为建议，最终须人工核对确认。</p></div>
    <form class="filter-bar" @submit.prevent="filters.page = 1; load()">
      <div class="field"><label for="queue-status">状态</label><select id="queue-status" v-model="filters.status" class="select"><option value="">全部队列状态</option><option value="REVIEW_QUEUED">{{ statusLabels.REVIEW_QUEUED }}</option><option value="REVIEWING">{{ statusLabels.REVIEWING }}</option><option value="RECOGNIZING_REVISION">{{ statusLabels.RECOGNIZING_REVISION }}</option></select></div>
      <div class="field"><label for="queue-priority">最低优先级</label><input id="queue-priority" v-model="filters.priority" class="input" type="number" step="1" placeholder="由服务端定义" /></div>
      <button class="button button-primary" type="submit">应用筛选</button>
    </form>
    <ErrorNotice v-if="error" :error="error" title="队列操作未完成" retryable @retry="load" />
    <section class="panel">
      <LoadingState v-if="loading" label="正在读取 assigned 复核队列" />
      <TaskTable v-else :items="items" review-mode empty-title="复核队列为空" empty-description="当前没有 assigned 给你或符合筛选条件的复核任务。">
        <template #actions="{ task }">
          <button v-if="task.status === 'REVIEW_QUEUED'" class="button button-primary button-small" type="button" :disabled="actionId === idOf(task)" @click="start(task)"><AppIcon name="play" :size="13" />开始</button>
          <button v-if="task.status === 'REVIEWING'" class="button button-secondary button-small" type="button" :disabled="actionId === idOf(task)" @click="release(task)">释放</button>
        </template>
      </TaskTable>
      <PaginationBar v-if="!loading && total" :page="filters.page" :page-size="filters.page_size" :total="total" :busy="loading" @change="filters.page = $event" />
    </section>
  </div>
</template>