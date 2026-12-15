<script setup>
import { useAuthStore } from '../stores/auth.js'
import { formatDate, shortId } from '../utils/format.js'
import AppIcon from './AppIcon.vue'
import StatusBadge from './StatusBadge.vue'
import EmptyState from './EmptyState.vue'

const props = defineProps({
  items: { type: Array, default: () => [] },
  reviewMode: Boolean,
  emptyTitle: { type: String, default: '暂无任务档案' },
  emptyDescription: { type: String, default: '当前授权范围与筛选条件下没有任务。' }
})
const auth = useAuthStore()

function idOf(task) {
  return task.task_id ?? task.id
}

function reviewable(task) {
  return props.reviewMode && auth.canReview && !['ARCHIVED', 'CANCELLED'].includes(task.status)
}
</script>

<template>
  <div v-if="items.length" class="table-wrap">
    <table class="data-table">
      <thead><tr><th>任务 / 原始文件</th><th>状态</th><th>最终类别</th><th v-if="auth.isAdmin">复核员</th><th>锁版本</th><th>更新时间</th><th><span class="sr-only">操作</span></th></tr></thead>
      <tbody>
        <tr v-for="task in items" :key="idOf(task)">
          <td>
            <RouterLink class="table-link" :to="{ name: 'task-detail', params: { taskId: idOf(task) } }"><span class="mono">{{ shortId(idOf(task)) }}</span></RouterLink>
            <div class="task-file truncate">{{ task.original_filename ?? task.original_asset?.original_filename ?? task.filename ?? '未提供原始文件名' }}</div>
            <div class="task-full-id mono">{{ idOf(task) }}</div>
          </td>
          <td><StatusBadge :status="task.status" /><div v-if="task.priority !== undefined" class="task-priority">优先级 {{ task.priority }}</div></td>
          <td><strong>{{ task.final_pattern?.name ?? task.final_pattern_name ?? task.final_pattern_code ?? '—' }}</strong><div v-if="task.final_outcome === 'unable_to_determine'" class="task-file">无法确定</div></td>
          <td v-if="auth.isAdmin">{{ task.assignee?.display_name ?? task.assignee_name ?? task.assigned_reviewer_name ?? task.reviewer?.display_name ?? '未分派' }}</td>
          <td><span class="tag mono">v{{ task.lock_version ?? 0 }}</span></td>
          <td>{{ formatDate(task.updated_at ?? task.created_at) }}</td>
          <td>
            <div class="cell-actions">
              <slot name="actions" :task="task" />
              <RouterLink v-if="reviewable(task)" class="button button-primary button-small" :to="{ name: 'review-workspace', params: { taskId: idOf(task) } }"><AppIcon name="review" :size="14" />复核</RouterLink>
              <RouterLink v-else class="button button-secondary button-small" :to="{ name: 'task-detail', params: { taskId: idOf(task) } }">详情<AppIcon name="chevron" :size="14" /></RouterLink>
            </div>
          </td>
        </tr>
      </tbody>
    </table>
  </div>
  <EmptyState v-else icon="tasks" :title="emptyTitle" :description="emptyDescription" />
</template>

<style scoped>
.task-file { max-width: 250px; margin-top: 5px; color: var(--muted); font-size: 10px; }
.task-full-id { max-width: 250px; margin-top: 4px; overflow: hidden; color: #4d5b72; font-size: 8px; text-overflow: ellipsis; white-space: nowrap; }
.task-priority { margin-top: 5px; color: var(--muted); font-size: 9px; }
</style>