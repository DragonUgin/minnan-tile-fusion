<script setup>
import { onMounted, reactive, ref, watch } from 'vue'
import { tasksApi } from '../api/resources.js'
import { DEFAULT_PAGE_SIZE } from '../constants.js'
import { useAuthStore } from '../stores/auth.js'
import { listOf, statusLabels } from '../utils/format.js'
import AppIcon from '../components/AppIcon.vue'
import PageHeader from '../components/PageHeader.vue'
import ErrorNotice from '../components/ErrorNotice.vue'
import LoadingState from '../components/LoadingState.vue'
import TaskTable from '../components/TaskTable.vue'
import PaginationBar from '../components/PaginationBar.vue'
import UploadPanel from '../components/UploadPanel.vue'

const auth = useAuthStore()
const items = ref([])
const total = ref(0)
const loading = ref(true)
const error = ref(null)
const showUpload = ref(false)
const filters = reactive({ task_id: '', status: '', page: 1, page_size: DEFAULT_PAGE_SIZE })

async function load() {
  loading.value = true
  error.value = null
  try {
    const response = await tasksApi.list({ ...filters, task_id: filters.task_id.trim() })
    const list = listOf(response.data)
    items.value = list.items
    total.value = list.total
    filters.page = list.page
  } catch (reason) {
    error.value = reason
    items.value = []
    total.value = 0
  } finally {
    loading.value = false
  }
}

function search() {
  filters.page = 1
  load()
}

function reset() {
  filters.task_id = ''
  filters.status = ''
  filters.page = 1
  load()
}

watch(() => filters.page, load)
onMounted(load)
</script>

<template>
  <div class="stack">
    <PageHeader eyebrow="TASK COLLECTION" title="任务档案" :description="auth.isAdmin ? '管理全部识别任务、分派与生命周期。' : auth.isReviewer ? '此处仅显示分配给当前复核员的任务。' : '查看本人上传、识别与人工确认任务。'">
      <template #actions><button class="button button-secondary" type="button" :disabled="loading" @click="load"><AppIcon name="refresh" :size="16" />刷新</button><button v-if="!auth.isReviewer" class="button button-primary" type="button" @click="showUpload = !showUpload"><AppIcon name="upload" :size="16" />{{ showUpload ? '收起上传' : '新建任务' }}</button></template>
    </PageHeader>
    <UploadPanel v-if="showUpload && !auth.isReviewer" @created="load" />
    <form class="filter-bar" @submit.prevent="search">
      <div class="field field-search"><label for="task-filter">任务 UUID</label><div class="search-input"><AppIcon name="search" :size="17" /><input id="task-filter" v-model="filters.task_id" class="input" placeholder="输入完整任务 ID" /></div></div>
      <div class="field"><label for="status-filter">任务状态</label><select id="status-filter" v-model="filters.status" class="select"><option value="">全部状态</option><option v-for="(label, status) in statusLabels" :key="status" :value="status">{{ label }} · {{ status }}</option></select></div>
      <div class="button-row"><button class="button button-primary" type="submit">查询</button><button class="button button-ghost" type="button" @click="reset">重置</button></div>
    </form>
    <ErrorNotice v-if="error" :error="error" retryable @retry="load" />
    <section class="panel">
      <div class="panel-header"><div><h2>授权任务清单</h2><p>归属和分派由服务端强制校验，前端筛选不会提升权限</p></div><span class="tag">每页 {{ filters.page_size }} 条</span></div>
      <LoadingState v-if="loading" />
      <TaskTable v-else :items="items" :review-mode="auth.canReview" />
      <PaginationBar v-if="!loading && total" :page="filters.page" :page-size="filters.page_size" :total="total" :busy="loading" @change="filters.page = $event" />
    </section>
  </div>
</template>