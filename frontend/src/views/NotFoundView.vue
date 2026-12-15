<script setup>
import AppIcon from '../components/AppIcon.vue'
</script>

<template>
  <main class="not-found"><span class="eyebrow">MINNAN TILE ARCHIVE / 404</span><AppIcon name="patterns" :size="42" /><h1>这页档案不存在</h1><p>地址可能已变更，或当前页面不属于已登记的工作区。</p><RouterLink class="button button-primary" to="/dashboard">返回档案总览</RouterLink></main>
</template>

<style scoped>
.not-found { display: flex; min-height: 100vh; align-items: center; justify-content: center; flex-direction: column; padding: 30px; text-align: center; }
.not-found > svg { margin: 20px; color: var(--indigo); }
.not-found h1 { margin-bottom: 10px; font-weight: 550; }
.not-found p { margin-bottom: 25px; color: var(--muted); font-size: 13px; }
</style>