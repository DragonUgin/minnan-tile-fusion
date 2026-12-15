<script setup>
import { computed } from 'vue'
import { statusLabels } from '../utils/format.js'

const props = defineProps({
  status: { type: String, default: '' },
  label: { type: String, default: '' }
})
const tone = computed(() => {
  if (['COMPLETED', 'published', 'PUBLISHED', 'active', 'ACTIVE', 'succeeded', 'SUCCEEDED'].includes(props.status)) return 'success'
  if (['FAILED', 'failed', 'ERROR', 'disabled', 'DISABLED'].includes(props.status)) return 'danger'
  if (['REVIEWING', 'RECOGNIZING', 'RECOGNIZING_REVISION', 'running', 'RUNNING'].includes(props.status)) return 'info'
  if (['REVIEW_QUEUED', 'UPLOADED', 'pending', 'PENDING', 'draft', 'DRAFT'].includes(props.status)) return 'warning'
  return 'neutral'
})
</script>

<template>
  <span class="status-badge" :class="`status-${tone}`"><i />{{ label || statusLabels[status] || status || '未知' }}</span>
</template>