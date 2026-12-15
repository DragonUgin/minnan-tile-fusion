<script setup>
import { computed } from 'vue'
import { formatDate, shortId } from '../utils/format.js'
import AppIcon from './AppIcon.vue'
import EmptyState from './EmptyState.vue'

const props = defineProps({
  items: { type: Array, default: () => [] },
  currentId: { type: String, default: '' },
  busy: Boolean
})
const emit = defineEmits(['select', 'undo', 'redo'])
const current = computed(() => props.items.find(item => (item.version_id ?? item.id ?? item.asset_version_id) === props.currentId))
function idOf(version) { return version.version_id ?? version.id ?? version.asset_version_id }
</script>

<template>
  <section class="version-panel">
    <div class="version-actions"><div><h3>非破坏式版本树</h3><p>历史版本不可变，撤销与重做保留分支</p></div><div class="button-row"><button class="button button-secondary button-small" type="button" :disabled="busy || !current?.parent_version_id" @click="emit('undo')"><AppIcon name="undo" :size="14" />版本撤销</button><button class="button button-secondary button-small" type="button" :disabled="busy || items.length < 2" @click="emit('redo')"><AppIcon name="redo" :size="14" />版本重做</button></div></div>
    <div v-if="items.length" class="version-list">
      <button v-for="version in items" :key="idOf(version)" class="version-item" :class="{ 'version-active': currentId === idOf(version) }" type="button" :disabled="busy" @click="emit('select', version)">
        <span class="version-node" />
        <span class="version-copy"><strong>{{ version.creation_reason ?? version.reason ?? 'derived' }} · {{ shortId(idOf(version)) }}</strong><small>{{ formatDate(version.created_at) }} · {{ version.operations?.length ?? version.operation_chain?.length ?? 0 }} 个操作</small><code>parent: {{ version.parent_version_id ?? 'root' }}</code></span>
        <span v-if="currentId === idOf(version)" class="tag">当前基线</span>
      </button>
    </div>
    <EmptyState v-else icon="copy" title="暂无版本记录" description="版本接口未返回记录；保存首个派生版本前请确认当前基线。" />
  </section>
</template>

<style scoped>
.version-panel { border-top: 1px solid var(--line); }
.version-actions { display: flex; align-items: center; justify-content: space-between; gap: 14px; padding: 16px 18px; }
.version-actions h3 { margin: 0 0 4px; font-size: 13px; }
.version-actions p { margin: 0; color: var(--muted); font-size: 10px; }
.version-list { display: flex; gap: 8px; padding: 0 18px 18px; overflow-x: auto; }
.version-item { position: relative; display: flex; min-width: 230px; min-height: 72px; align-items: center; gap: 10px; padding: 11px; color: var(--text-soft); border: 1px solid var(--line); border-radius: 8px; background: #0a0f17; cursor: pointer; text-align: left; }
.version-item:hover { border-color: var(--line-bright); }
.version-active { border-color: var(--indigo-strong); background: var(--indigo-dim); }
.version-node { width: 9px; height: 9px; flex: 0 0 auto; transform: rotate(45deg); border: 1px solid var(--indigo); background: #17203a; }
.version-copy { display: flex; min-width: 0; flex: 1; flex-direction: column; gap: 5px; }
.version-copy strong { font-size: 10px; font-weight: 580; }
.version-copy small { color: var(--muted); font-size: 9px; }
.version-copy code { color: #53627a; font-size: 8px; }
@media (max-width: 640px) { .version-actions { align-items: flex-start; flex-direction: column; } }
</style>