<script setup>
import AppIcon from './AppIcon.vue'

defineProps({
  error: { type: Object, default: null },
  title: { type: String, default: '数据未能载入' },
  compact: Boolean,
  retryable: Boolean
})
const emit = defineEmits(['retry'])
</script>

<template>
  <div v-if="error" class="error-notice" :class="{ 'error-compact': compact }" role="alert">
    <AppIcon name="warning" :size="22" />
    <div class="error-copy">
      <strong>{{ title }}</strong>
      <p>{{ error.message ?? String(error) }}</p>
      <div class="error-meta mono">
        <span v-if="error.code">{{ error.code }}</span>
        <span v-if="error.requestId">request_id: {{ error.requestId }}</span>
      </div>
      <details v-if="error.details" class="error-details">
        <summary>查看服务端提供的错误详情</summary>
        <pre>{{ JSON.stringify(error.details, null, 2) }}</pre>
      </details>
    </div>
    <button v-if="retryable" class="button button-secondary" type="button" @click="emit('retry')">
      重试
    </button>
  </div>
</template>