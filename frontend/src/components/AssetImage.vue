<script setup>
import { computed, ref, watch } from 'vue'
import { assetUrl } from '../api/client.js'
import AppIcon from './AppIcon.vue'

const props = defineProps({
  assetId: { type: String, default: '' },
  alt: { type: String, default: '花砖资产图像' },
  contain: { type: Boolean, default: true }
})
const emit = defineEmits(['load', 'error'])
const failed = ref(false)
const loaded = ref(false)
const src = computed(() => assetUrl(props.assetId))

watch(src, () => {
  failed.value = false
  loaded.value = false
})

function onLoad(event) {
  loaded.value = true
  emit('load', event)
}

function onError() {
  failed.value = true
  loaded.value = false
  emit('error', new Error('授权图像载入失败，请检查资产权限与 API 连接'))
}
</script>

<template>
  <div class="asset-image" :class="{ 'asset-contain': contain }">
    <div v-if="!assetId" class="asset-placeholder"><AppIcon name="patterns" :size="28" /><span>未提供资产 ID</span></div>
    <div v-else-if="failed" class="asset-placeholder asset-error"><AppIcon name="warning" :size="25" /><span>图像未能载入</span><small>请检查 API 连接与资产授权</small></div>
    <div v-else-if="!loaded" class="asset-placeholder"><span class="spinner" /><span>正在读取授权图像</span></div>
    <img v-show="assetId && !failed" :key="src" :src="src" :alt="alt" @load="onLoad" @error="onError" />
  </div>
</template>