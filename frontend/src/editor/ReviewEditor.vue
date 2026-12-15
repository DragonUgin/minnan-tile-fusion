<script setup>
import { computed, reactive, ref, watch } from 'vue'
import { tasksApi } from '../api/resources.js'
import { createRequestId } from '../api/client.js'
import { useUiStore } from '../stores/ui.js'
import { assetIdOf, currentAssetFrom, operationLabel, validateQuad } from '../utils/review.js'
import { useOperationChain } from './useOperationChain.js'
import ReviewCanvas from './ReviewCanvas.vue'
import AppIcon from '../components/AppIcon.vue'
import ErrorNotice from '../components/ErrorNotice.vue'
import AssetImage from '../components/AssetImage.vue'
import VersionTimeline from '../components/VersionTimeline.vue'

const props = defineProps({
  taskId: { type: String, required: true },
  task: { type: Object, required: true },
  workPackage: { type: Object, required: true },
  versions: { type: Array, default: () => [] },
  selectedVersion: { type: Object, default: null },
  parentBusy: Boolean
})
const emit = defineEmits(['updated', 'select-version'])
const ui = useUiStore()
const canvas = ref(null)
const tool = ref('select')
const angle = ref(15)
const busy = ref('')
const error = ref(null)
const preview = ref(null)
const previewAssetId = ref('')
const suggestions = ref([])
const appliedSuggestionId = ref('')
const quad = reactive([{ x: .08, y: .08 }, { x: .92, y: .08 }, { x: .92, y: .92 }, { x: .08, y: .92 }])
const chain = useOperationChain()
const selectedId = computed(() => props.selectedVersion?.version_id ?? props.selectedVersion?.id ?? props.selectedVersion?.asset_version_id ?? '')
const baseAssetId = computed(() => assetIdOf(props.selectedVersion?.asset ?? props.selectedVersion) ?? assetIdOf(currentAssetFrom(props.workPackage)))
const naturalSize = computed(() => {
  const asset = props.selectedVersion?.asset ?? currentAssetFrom(props.workPackage) ?? props.selectedVersion ?? {}
  return { width: Number(asset.width ?? props.selectedVersion?.width), height: Number(asset.height ?? props.selectedVersion?.height) }
})
const isBusy = computed(() => Boolean(busy.value || props.parentBusy))
const pointNames = ['左上', '右上', '右下', '左下']
const tools = [
  { id: 'select', label: '浏览', icon: 'eye' },
  { id: 'crop', label: '矩形裁剪', icon: 'crop' },
  { id: 'mask-keep', label: '矩形保留', icon: 'mask' },
  { id: 'mask-remove', label: '矩形移除', icon: 'mask' },
  { id: 'polygon-keep', label: '多边形保留', icon: 'patterns' },
  { id: 'polygon-remove', label: '多边形移除', icon: 'patterns' },
  { id: 'perspective', label: '四点透视', icon: 'perspective' }
]

watch(selectedId, () => {
  chain.reset()
  preview.value = null
  previewAssetId.value = ''
  suggestions.value = []
  appliedSuggestionId.value = ''
  tool.value = 'select'
})

function captureError(reason) {
  error.value = reason
  ui.notifyError(reason)
}

function addOperation(operation) {
  try {
    chain.push(operation)
    preview.value = null
    previewAssetId.value = ''
    error.value = null
  } catch (reason) {
    captureError(reason)
  }
}

function addRotate(value) {
  addOperation({ type: 'rotate', angle_degrees: Number(value), expand_canvas: true })
}

function addQuarterTurn(turns) {
  addOperation({ type: 'rotate_90', quarter_turns: turns })
}

function selectTool(value) {
  tool.value = value
  error.value = null
  if (value === 'perspective') {
    canvas.value?.setQuad(quad.map(point => ({ ...point })))
  }
}

function updateQuad(points) {
  if (!points) return
  points.forEach((point, index) => Object.assign(quad[index], point))
}

function updateQuadCoordinate(index, axis, event) {
  const value = Number(event.target.value)
  if (!Number.isFinite(value)) return
  quad[index][axis] = Math.max(0, Math.min(1, value))
  canvas.value?.setQuad(quad.map(point => ({ ...point })))
}

function addPerspective() {
  try {
    const points = canvas.value?.getQuad() ?? quad.map(point => ({ ...point }))
    validateQuad(points)
    if (!Number.isInteger(naturalSize.value.width) || !Number.isInteger(naturalSize.value.height)) throw new Error('当前版本缺少有效图像宽高，无法生成 output_size')
    if (appliedSuggestionId.value) addOperation({ type: 'perspective_suggestion_applied', suggestion_id: appliedSuggestionId.value, source_quad: points })
    addOperation({ type: 'perspective_rectify', source_quad: points, output_size: naturalSize.value, interpolation: 'bilinear', border_mode: 'constant' })
  } catch (reason) {
    captureError(reason)
  }
}

async function loadSuggestions() {
  if (!selectedId.value) {
    captureError(new Error('缺少基线版本，无法请求透视建议'))
    return
  }
  busy.value = 'suggest'
  error.value = null
  try {
    const response = await tasksApi.suggestPerspective(props.taskId, { asset_version_id: selectedId.value })
    const data = response.data ?? {}
    suggestions.value = data.perspective_suggestions ?? data.suggestions ?? data.items ?? []
    if (!suggestions.value.length) ui.notify('服务端未返回透视建议，可手动设置四点', 'info')
  } catch (reason) {
    captureError(reason)
  } finally {
    busy.value = ''
  }
}

function applySuggestion(suggestion) {
  const points = suggestion.source_quad ?? suggestion.quad ?? suggestion.points
  try {
    validateQuad(points)
    appliedSuggestionId.value = suggestion.suggestion_id ?? suggestion.id
    updateQuad(points)
    tool.value = 'perspective'
    canvas.value?.setQuad(points)
    ui.notify('建议已载入画布，请人工检查后再加入操作链', 'info')
  } catch (reason) {
    captureError(reason)
  }
}

function versionIdOf(version) {
  return version?.version_id ?? version?.asset_version_id ?? version?.id ?? ''
}

async function createPreview() {
  if (!chain.operations.value.length) return
  busy.value = 'preview'
  error.value = null
  const idempotency = createRequestId()
  try {
    const response = await tasksApi.preview(props.taskId, {
      base_version_id: selectedId.value,
      operations: chain.operations.value
    }, idempotency)
    preview.value = response.data
    const data = response.data ?? {}
    previewAssetId.value = data.preview_asset_id ?? assetIdOf(data.preview_asset) ?? assetIdOf(data.asset) ?? assetIdOf(data.preview) ?? data.asset_id ?? ''
    ui.notify('可重建预览已生成，当前版本指针未改变', 'success', `request_id: ${response.requestId}`)
  } catch (reason) {
    captureError(reason)
  } finally {
    busy.value = ''
  }
}

async function saveVersion() {
  if (!chain.operations.value.length) return
  busy.value = 'save'
  error.value = null
  const idempotency = createRequestId()
  try {
    const response = await tasksApi.createVersion(props.taskId, {
      base_version_id: selectedId.value,
      expected_lock_version: props.task.lock_version,
      operations: chain.operations.value
    }, idempotency)
    chain.reset()
    preview.value = null
    previewAssetId.value = ''
    canvas.value?.clearAnnotations()
    ui.notify('派生版本已保存，原始资产未修改', 'success', `request_id: ${response.requestId}`)
    emit('updated', response.data?.version?.version_id ?? response.data?.version_id ?? response.data?.asset_version_id ?? response.data?.id)
  } catch (reason) {
    captureError(reason)
    if (reason.status === 409) emit('updated')
  } finally {
    busy.value = ''
  }
}

async function changeVersion(direction) {
  const targetVersionId = direction === 'undo'
    ? props.selectedVersion?.parent_version_id
    : versionIdOf(props.versions.find(version => version.parent_version_id === selectedId.value))
  if (!targetVersionId) {
    error.value = new Error(direction === 'undo' ? '当前版本没有可撤销的父版本' : '当前版本没有可重做的直接子版本')
    return
  }
  busy.value = direction
  error.value = null
  try {
    const response = await tasksApi[direction](props.taskId, {
      target_version_id: targetVersionId,
      expected_lock_version: props.task.lock_version
    })
    chain.reset()
    canvas.value?.clearAnnotations()
    ui.notify(direction === 'undo' ? '已撤销到授权版本分支，历史仍保留' : '已重做到既有版本分支', 'success', `request_id: ${response.requestId}`)
    emit('updated', response.data?.version_id ?? response.data?.current_version_id)
  } catch (reason) {
    captureError(reason)
    if (reason.status === 409) emit('updated')
  } finally {
    busy.value = ''
  }
}

function localUndo() {
  chain.undo()
  canvas.value?.clearAnnotations()
  preview.value = null
  previewAssetId.value = ''
}

function localRedo() {
  chain.redo()
  preview.value = null
  previewAssetId.value = ''
}
</script>

<template>
  <section class="panel review-editor">
    <div class="panel-header editor-header"><div><div class="panel-title"><AppIcon name="edit" :size="18" /><h2>非破坏式图像处理</h2></div><p>基线 <span class="mono">{{ selectedId || '—' }}</span> · 锁版本 {{ task.lock_version }}</p></div><span class="tag">review.v1</span></div>
    <div class="editor-layout">
      <div class="editor-stage">
        <ReviewCanvas ref="canvas" :asset-id="baseAssetId" :tool="tool" :disabled="isBusy || task.status === 'ARCHIVED'" @operation="addOperation" @quad-change="updateQuad" @error="captureError" />
        <div class="operation-toolbar" aria-label="画布工具">
          <button v-for="item in tools" :key="item.id" class="tool-button" :class="{ 'tool-active': tool === item.id }" type="button" :disabled="isBusy" @click="selectTool(item.id)"><AppIcon :name="item.icon" :size="17" /><span>{{ item.label }}</span></button>
        </div>
      </div>
      <aside class="editor-controls">
        <ErrorNotice v-if="error" :error="error" title="编辑操作未完成" compact />
        <div class="control-section"><h3>旋转</h3><div class="rotate-input"><input v-model.number="angle" class="input" type="number" min="-360" max="360" step="0.1" aria-label="任意旋转角度，顺时针为正" /><button class="button button-secondary button-small" type="button" :disabled="isBusy || !Number.isFinite(angle) || angle === 0" @click="addRotate(angle)">添加角度</button></div><p>任意角度以顺时针为正，自动扩展画布</p><div class="button-row"><button class="button button-secondary button-small" type="button" :disabled="isBusy" @click="addQuarterTurn(3)">−90°</button><button class="button button-secondary button-small" type="button" :disabled="isBusy" @click="addQuarterTurn(1)">+90°</button><button class="button button-secondary button-small" type="button" :disabled="isBusy" @click="addQuarterTurn(2)">180°</button></div></div>
        <div v-if="tool.startsWith('polygon-')" class="control-section"><h3>多边形输入</h3><p>当前模式：{{ tool === 'polygon-keep' ? '保留区域内' : '移除区域内' }}，不会直接覆盖原图。</p><button class="button button-primary button-small" type="button" @click="canvas?.finishPolygon()">完成多边形</button></div>
        <div class="control-section"><div class="control-title"><h3>二维透视校正</h3><button class="button button-secondary button-small" type="button" :disabled="isBusy" @click="loadSuggestions">{{ busy === 'suggest' ? '载入中…' : '获取自动建议' }}</button></div><p>仅二维单应变换，不是三维重建。自动建议必须人工接受后才进入操作链。</p><div v-if="suggestions.length" class="suggestion-list"><div v-for="suggestion in suggestions" :key="suggestion.suggestion_id ?? suggestion.id"><span class="mono">{{ (suggestion.suggestion_id ?? suggestion.id)?.slice(0, 8) }}</span><button class="button button-secondary button-small" type="button" @click="applySuggestion(suggestion)">载入并调整</button></div></div><div v-if="tool === 'perspective'" class="quad-editor"><div v-for="(point, index) in quad" :key="pointNames[index]" class="quad-row"><span>{{ pointNames[index] }}</span><label>x <input :value="point.x" type="number" min="0" max="1" step="0.001" @change="updateQuadCoordinate(index, 'x', $event)" /></label><label>y <input :value="point.y" type="number" min="0" max="1" step="0.001" @change="updateQuadCoordinate(index, 'y', $event)" /></label></div><button class="button button-clay button-small" type="button" :disabled="isBusy" @click="addPerspective"><AppIcon name="perspective" :size="14" />加入透视操作链</button></div></div>
      </aside>
    </div>
    <div class="operation-chain">
      <div class="operation-chain-header"><div><h3>待提交有序操作链 <span>{{ chain.operations.value.length }}</span></h3><p>每项坐标均相对该操作输入画布；数组顺序不可交换</p></div><div class="button-row"><button class="button button-ghost button-small" type="button" :disabled="!chain.canUndo.value || isBusy" @click="localUndo"><AppIcon name="undo" :size="14" />撤销待提交</button><button class="button button-ghost button-small" type="button" :disabled="!chain.canRedo.value || isBusy" @click="localRedo"><AppIcon name="redo" :size="14" />重做待提交</button></div></div>
      <ol v-if="chain.operations.value.length" class="operation-list"><li v-for="(operation, index) in chain.operations.value" :key="`${index}-${operation.type}`"><span class="operation-index">{{ String(index + 1).padStart(2, '0') }}</span><div><strong>{{ operationLabel(operation) }}</strong><code>{{ JSON.stringify(operation) }}</code></div><button class="icon-button" type="button" aria-label="移除此操作" :disabled="isBusy" @click="chain.remove(index)"><AppIcon name="close" :size="14" /></button></li></ol>
      <div v-else class="operation-empty">尚未添加处理操作。画布上的选区只有在加入此操作链后才会用于服务端预览。</div>
      <div class="operation-actions"><button class="button button-secondary" type="button" :disabled="!chain.operations.value.length || isBusy || !selectedId" @click="createPreview"><AppIcon name="eye" :size="16" />{{ busy === 'preview' ? '生成中…' : '生成服务端预览' }}</button><button class="button button-primary" type="button" :disabled="!chain.operations.value.length || isBusy || !selectedId" @click="saveVersion"><AppIcon name="save" :size="16" />{{ busy === 'save' ? '保存中…' : '保存为派生版本' }}</button></div>
    </div>
    <div v-if="preview" class="preview-result"><div><h3>服务端预览</h3><p>预览不会修改当前版本，也不能直接用于重识别；请先保存版本。</p><pre class="code-block">{{ JSON.stringify(preview, null, 2) }}</pre></div><AssetImage v-if="previewAssetId" :asset-id="previewAssetId" alt="服务端派生操作预览" /><div v-else class="notice notice-warning"><AppIcon name="warning" :size="17" /><p>接口已返回预览结果，但未提供可识别的预览资产 ID，请查看响应详情。</p></div></div>
    <VersionTimeline :items="versions" :current-id="selectedId" :busy="isBusy" @select="emit('select-version', $event)" @undo="changeVersion('undo')" @redo="changeVersion('redo')" />
  </section>
</template>

<style scoped>
.review-editor { overflow: hidden; }
.editor-header .mono { color: var(--text-soft); font-size: 9px; }
.editor-layout { display: grid; grid-template-columns: minmax(0, 1fr) 320px; border-bottom: 1px solid var(--line); }
.editor-stage { min-width: 0; padding: 18px; border-right: 1px solid var(--line); }
.editor-controls { max-height: 760px; padding: 16px; overflow-y: auto; background: rgba(8, 12, 19, .35); }
.operation-toolbar { display: flex; flex-wrap: wrap; gap: 5px; margin-top: 12px; }
.tool-button { display: inline-flex; min-height: 40px; align-items: center; gap: 6px; padding: 8px 10px; color: var(--muted); border: 1px solid var(--line); border-radius: 6px; background: #0c111b; cursor: pointer; font-size: 10px; }
.tool-button:hover { color: var(--text); border-color: var(--line-bright); }
.tool-active { color: #dfe4ff; border-color: var(--indigo-strong); background: var(--indigo-dim); }
.control-section { padding: 15px 0; border-bottom: 1px solid var(--line-soft); }
.control-section:first-of-type { padding-top: 0; }
.control-section h3 { margin: 0 0 10px; font-size: 12px; }
.control-section p { color: var(--muted); font-size: 10px; line-height: 1.65; }
.control-title { display: flex; align-items: center; justify-content: space-between; gap: 8px; }
.rotate-input { display: grid; grid-template-columns: 1fr auto; gap: 7px; }
.rotate-input .input { min-width: 0; }
.suggestion-list { display: flex; flex-direction: column; gap: 7px; margin: 10px 0; }
.suggestion-list > div { display: flex; align-items: center; justify-content: space-between; gap: 8px; padding: 8px; border: 1px solid var(--line); border-radius: 6px; }
.suggestion-list .mono { color: var(--clay); font-size: 10px; }
.quad-editor { display: flex; flex-direction: column; gap: 8px; margin-top: 12px; }
.quad-row { display: grid; grid-template-columns: 36px 1fr 1fr; align-items: center; gap: 7px; color: var(--muted); font-size: 9px; }
.quad-row label { display: flex; align-items: center; gap: 4px; }
.quad-row input { width: 100%; min-width: 0; height: 34px; padding: 5px; color: var(--text-soft); border: 1px solid var(--line); border-radius: 5px; background: #080d15; font-family: Consolas, monospace; font-size: 9px; }
.operation-chain { padding: 18px; }
.operation-chain-header { display: flex; align-items: flex-start; justify-content: space-between; gap: 12px; }
.operation-chain h3 { margin: 0 0 5px; font-size: 13px; }
.operation-chain h3 span { display: inline-flex; min-width: 20px; justify-content: center; margin-left: 5px; padding: 2px 5px; color: var(--indigo); border-radius: 4px; background: var(--indigo-dim); font-family: Consolas, monospace; font-size: 10px; }
.operation-chain-header p { margin: 0; color: var(--muted); font-size: 10px; }
.operation-list { display: flex; flex-direction: column; gap: 7px; margin: 15px 0; padding: 0; list-style: none; }
.operation-list li { display: flex; align-items: center; gap: 11px; padding: 9px 10px; border: 1px solid var(--line); border-radius: 7px; background: #0a0f17; }
.operation-index { color: var(--indigo); font-family: Consolas, monospace; font-size: 10px; }
.operation-list li > div { display: flex; min-width: 0; flex: 1; flex-direction: column; gap: 4px; }
.operation-list strong { font-size: 11px; }
.operation-list code { overflow: hidden; color: var(--muted); font-size: 8px; text-overflow: ellipsis; white-space: nowrap; }
.operation-list .icon-button { width: 32px; height: 32px; }
.operation-empty { margin: 15px 0; padding: 20px; color: var(--muted); border: 1px dashed var(--line); border-radius: 8px; font-size: 11px; text-align: center; }
.operation-actions { display: flex; justify-content: flex-end; gap: 10px; }
.preview-result { display: grid; grid-template-columns: 1fr 1fr; gap: 18px; padding: 18px; border-top: 1px solid var(--line); background: rgba(101, 120, 236, .025); }
.preview-result h3 { margin-bottom: 6px; font-size: 13px; }
.preview-result p { color: var(--muted); font-size: 10px; }
.preview-result .asset-image { min-height: 300px; }
@media (max-width: 1180px) { .editor-layout { grid-template-columns: 1fr; } .editor-stage { border-right: 0; border-bottom: 1px solid var(--line); } .editor-controls { max-height: none; } }
@media (max-width: 640px) { .editor-stage, .operation-chain { padding: 12px; } .operation-chain-header { flex-direction: column; } .operation-actions { flex-direction: column; } .preview-result { grid-template-columns: 1fr; } .tool-button { min-height: 44px; } }
</style>