<script setup>
import AppIcon from './AppIcon.vue'

defineProps({
  icon: { type: String, default: 'archive' },
  title: { type: String, default: '暂无记录' },
  description: { type: String, default: '当前筛选条件下没有可显示的数据。' }
})
</script>

<template>
  <div class="empty-state">
    <span class="empty-icon"><AppIcon :name="icon" :size="25" /></span>
    <h3>{{ title }}</h3>
    <p>{{ description }}</p>
    <slot />
  </div>
</template>