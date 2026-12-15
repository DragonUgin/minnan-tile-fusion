<script setup>
defineProps({ label: { type: String, default: '正在读取档案数据' } })
</script>

<template>
  <div class="loading-state" role="status">
    <span class="spinner" aria-hidden="true" />
    <span>{{ label }}</span>
  </div>
</template>