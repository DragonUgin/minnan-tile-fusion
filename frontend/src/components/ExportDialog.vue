<script setup>
import { reactive, ref, watch } from 'vue'
import { exportsApi } from '../api/resources.js'
import { useAuthStore } from '../stores/auth.js'
import { useUiStore } from '../stores/ui.js'
import { rememberExport } from '../utils/exportHistory.js'
import BaseModal from './BaseModal.vue'
import ErrorNotice from './ErrorNotice.vue'
import AppIcon from './AppIcon.vue'

const props = defineProps({
  open: Boolean,
  taskIds: { type: Array, default: () => [] }
})
const emit = defineEmits(['close', 'created'])
const auth = useAuthStore()
const ui = useUiStore()
const format = ref('zip')
const include = reactive({ original_assets: true, derived_assets: true, attempts: true, review_actions: true })
const busy = ref(false)
const error = ref(null)
const result = ref(null)

watch(() => props.open, value => {
  if (value) {
    error.value = null
    result.value = null
  }
})

async function submit() {
  busy.value = true
  error.value = null
  const body = { format: format.value, scope: { task_ids: [...props.taskIds] }, include: { ...include } }
  try {
    const response = await exportsApi.create(body)
    result.value = response.data
    const ownerId = auth.user?.user_id ?? auth.user?.id
    rememberExport(ownerId, response.data, { ...body, requestId: response.requestId })
    ui.notify('导出请求已创建', 'success', `request_id: ${response.requestId}`)
    emit('created', response.data)
  } catch (reason) {
    error.value = reason
  } finally {
    busy.value = false
  }
}
</script>

<template>
  <BaseModal :open="open" title="创建授权导出" :description="`已选择 ${taskIds.length} 个任务；服务端仍会重新校验归属与分派权限。`" :busy="busy" @close="emit('close')">
    <div class="stack">
      <ErrorNotice v-if="error" :error="error" title="导出创建失败" compact />
      <div class="field"><label for="export-format">文件格式</label><select id="export-format" v-model="format" class="select"><option value="json">JSON · 结构化结果</option><option value="csv">CSV · UTF-8 表格</option><option value="zip">ZIP · 图像与清单</option></select></div>
      <fieldset class="export-options"><legend>包含内容</legend><label v-for="(value, key) in include" :key="key" class="checkbox-label"><input v-model="include[key]" type="checkbox" />{{ { original_assets: '原始资产', derived_assets: '派生资产', attempts: '识别 attempts', review_actions: '人工复核动作' }[key] }}</label></fieldset>
      <div class="notice"><AppIcon name="info" :size="17" /><p>ZIP 使用安全生成名与 manifest，不包含服务器路径。导出创建后可在导出中心查询状态与下载。</p></div>
      <div v-if="result" class="notice"><AppIcon name="check" :size="17" /><p>导出 ID：<span class="mono">{{ result.export_id ?? result.id }}</span><br />状态：{{ result.status ?? '已创建' }}</p></div>
    </div>
    <template #footer>
      <button class="button button-secondary" type="button" :disabled="busy" @click="emit('close')">关闭</button>
      <RouterLink v-if="result" class="button button-secondary" :to="{ name: 'exports' }" @click="emit('close')">前往导出中心</RouterLink>
      <button v-if="!result" class="button button-primary" type="button" :disabled="busy || !taskIds.length" @click="submit"><AppIcon name="exports" :size="16" />{{ busy ? '正在创建…' : '创建导出' }}</button>
    </template>
  </BaseModal>
</template>

<style scoped>
.export-options { display: grid; grid-template-columns: 1fr 1fr; gap: 4px 12px; margin: 0; padding: 14px; border: 1px solid var(--line); border-radius: 8px; }
.export-options legend { padding: 0 7px; color: var(--text-soft); font-size: 12px; }
</style>