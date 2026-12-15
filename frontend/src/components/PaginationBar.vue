<script setup>
import { computed } from 'vue'
import { DEFAULT_PAGE_SIZE } from '../constants.js'
import AppIcon from './AppIcon.vue'

const props = defineProps({
  page: { type: Number, default: 1 },
  pageSize: { type: Number, default: DEFAULT_PAGE_SIZE },
  total: { type: Number, default: 0 },
  busy: Boolean
})
const emit = defineEmits(['change'])
const pages = computed(() => Math.max(1, Math.ceil(props.total / props.pageSize)))
</script>

<template>
  <div class="pagination">
    <span>共 <strong>{{ total }}</strong> 条 · 第 {{ page }} / {{ pages }} 页</span>
    <div>
      <button class="button button-secondary button-icon" type="button" aria-label="上一页" :disabled="page <= 1 || busy" @click="emit('change', page - 1)"><AppIcon name="chevron" class="flip" :size="16" /></button>
      <button class="button button-secondary button-icon" type="button" aria-label="下一页" :disabled="page >= pages || busy" @click="emit('change', page + 1)"><AppIcon name="chevron" :size="16" /></button>
    </div>
  </div>
</template>