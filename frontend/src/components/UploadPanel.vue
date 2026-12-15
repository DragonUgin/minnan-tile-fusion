<script setup>
import { computed, onBeforeUnmount, reactive, ref } from 'vue'
import { tasksApi } from '../api/resources.js'
import { createRequestId } from '../api/client.js'
import { formatBytes, shortId } from '../utils/format.js'
import AppIcon from './AppIcon.vue'
import ErrorNotice from './ErrorNotice.vue'
import QuadPicker from './QuadPicker.vue'

const emit = defineEmits(['created'])
const fileInput = ref(null)
const file = ref(null)
const phase = ref('idle')
const progress = ref(0)
const hash = ref('')
const dimensions = ref(null)
const error = ref(null)
const result = ref(null)
const description = ref('')
const requestId = ref('')
const notice = ref('')
const knownHashes = reactive(new Map())
const previewUrl = ref('')
const quad = ref(null)
const cleanEnabled = ref(true)
let idempotencyKey = createRequestId()
const busy = computed(() => ['hashing', 'uploading', 'processing'].includes(phase.value))
const canSubmit = computed(() => Boolean(file.value) && phase.value === 'ready' && (!cleanEnabled.value || quad.value))
const matchDecision = computed(() => result.value?.match_decision ?? '')
const matchedPattern = computed(() => result.value?.matched_pattern ?? null)

async function inspectFile(selected) {
  if (selected.size > 10 * 1024 * 1024) throw new Error('文件超过 10 MiB 默认限制，请选择较小的图像')
  const extension = selected.name.split('.').pop()?.toLowerCase()
  if (!['jpg', 'jpeg', 'png', 'tif', 'tiff', 'bmp', 'webp'].includes(extension)) throw new Error('请选择 JPEG、PNG、TIFF、BMP 或 WebP 图像')
  const buffer = await selected.arrayBuffer()
  const subtle = globalThis.crypto?.subtle
  if (subtle) {
    const digest = await subtle.digest('SHA-256', buffer)
    hash.value = Array.from(new Uint8Array(digest), value => value.toString(16).padStart(2, '0')).join('')
  } else {
    hash.value = ''
    notice.value = '当前非安全上下文无法本地计算SHA-256，将由服务端校验/去重'
  }
  dimensions.value = null
  try {
    const bitmap = await createImageBitmap(selected)
    dimensions.value = { width: bitmap.width, height: bitmap.height }
    bitmap.close()
    if (bitmap.width * bitmap.height > 20000000) throw new Error('解码像素超过 2000 万默认限制')
  } catch (reason) {
    if (reason.message.includes('2000')) throw reason
    notice.value = '浏览器无法预检此格式，仍将由服务端执行真实解码、格式与像素校验'
  }
}

async function selectFile(event) {
  const selected = event.target.files?.[0]
  if (!selected) return
  error.value = null
  result.value = null
  notice.value = ''
  phase.value = 'hashing'
  file.value = selected
  try {
    await inspectFile(selected)
    idempotencyKey = createRequestId()
    setPreview(selected)
    phase.value = 'ready'
    if (hash.value && knownHashes.has(hash.value)) notice.value = `本次会话曾上传相同内容（任务 ${shortId(knownHashes.get(hash.value))}），服务端可能返回去重复用结果`
  } catch (reason) {
    error.value = reason
    phase.value = 'idle'
  }
}

function setPreview(selected) {
  if (previewUrl.value) URL.revokeObjectURL(previewUrl.value)
  quad.value = null
  try {
    previewUrl.value = URL.createObjectURL(selected)
  } catch {
    previewUrl.value = ''
  }
}

function clearPreview() {
  if (previewUrl.value) URL.revokeObjectURL(previewUrl.value)
  previewUrl.value = ''
  quad.value = null
}

function updateQuad(points) {
  quad.value = points
}

async function submit() {
  if (!file.value || busy.value) return
  error.value = null
  result.value = null
  progress.value = 0
  phase.value = 'uploading'
  const form = new FormData()
  form.append('file', file.value)
  const note = description.value.trim()
  if (note) form.append('description', note)
  if (cleanEnabled.value && quad.value) form.append('quad', JSON.stringify(quad.value))
  try {
    const response = await tasksApi.create(form, idempotencyKey, value => { progress.value = value })
    phase.value = 'processing'
    result.value = response.data
    requestId.value = response.requestId
    phase.value = 'success'
    const taskId = response.data?.task_id ?? response.data?.id
    if (taskId && hash.value) knownHashes.set(hash.value, taskId)
    if (response.data?.deduplicated) notice.value = `检测到同内容图像，已复用任务 ${response.data.duplicate_of_task_id ?? taskId}；未新建重复 attempt`
    else if (response.replayed) notice.value = '相同幂等请求已重放，未重复创建任务'
    else notice.value = '任务创建成功，识别状态请在任务详情中刷新查看'
    if (response.data?.match_decision === 'DB_MISS') notice.value += '；未命中数据库，已生成待入库草稿，需复核员与管理员双签后入库'
    else if (response.data?.match_decision === 'DB_HIT') notice.value += '；命中数据库参考纹样，仍需人工确认'
    if (response.data?.requested_payload_applied === false) notice.value += '；本次附加元数据未应用到既有任务'
    emit('created', response.data)
  } catch (reason) {
    error.value = reason
    phase.value = 'ready'
  }
}

function reset() {
  file.value = null
  description.value = ''
  hash.value = ''
  dimensions.value = null
  result.value = null
  notice.value = ''
  error.value = null
  phase.value = 'idle'
  progress.value = 0
  clearPreview()
  if (fileInput.value) fileInput.value.value = ''
}

onBeforeUnmount(clearPreview)
</script>

<template>
  <section class="panel upload-panel">
    <div class="panel-header">
      <div><div class="panel-title"><AppIcon name="upload" :size="18" /><h2>上传单块花砖</h2></div><p>支持 JPEG、PNG、TIFF、BMP、WebP · 默认不超过 10 MiB / 2000 万像素</p></div>
      <span class="tag">SHA-256 去重</span>
    </div>
    <div class="panel-body stack">
      <label class="upload-drop" :class="{ 'upload-drop-active': file }">
        <input ref="fileInput" class="sr-only" type="file" accept=".jpg,.jpeg,.png,.tif,.tiff,.bmp,.webp,image/jpeg,image/png,image/tiff,image/bmp,image/webp" :disabled="busy" @change="selectFile" />
        <span class="upload-symbol"><AppIcon :name="file ? 'patterns' : 'plus'" :size="24" /></span>
        <span v-if="!file"><strong>选择一块完整花砖的图像</strong><small>点击浏览本地文件；不会自动分割多花砖或补全残缺区域</small></span>
        <span v-else><strong>{{ file.name }}</strong><small>{{ formatBytes(file.size) }}<template v-if="dimensions"> · {{ dimensions.width }} × {{ dimensions.height }} px</template></small></span>
      </label>
      <div class="field">
        <label for="upload-description">文字说明（可选）</label>
        <textarea id="upload-description" v-model="description" class="textarea" maxlength="2000" :disabled="busy" placeholder="例如：拍自某祠堂墙面的花砖细节，主色偏橙；未填说明不影响识别" />
        <p class="field-hint">说明会随任务保存；未命中数据库时可作为待入库草稿的默认名称与描述。</p>
      </div>
      <div v-if="hash" class="hash-row"><span>内容摘要</span><code>{{ hash }}</code><button class="icon-button" type="button" title="重新选择" aria-label="重新选择文件" :disabled="busy" @click="reset"><AppIcon name="close" :size="15" /></button></div>
      <div v-if="file && !busy" class="clean-block">
        <div class="clean-head">
          <div><strong>清洗校正（人工四角）</strong><small>拖动画布四角或用数值框微调；服务端先按四角做透视校正并裁成正方形成品，再送入识别</small></div>
          <label class="clean-switch"><input v-model="cleanEnabled" type="checkbox" /> 启用清洗</label>
        </div>
        <QuadPicker v-if="cleanEnabled && previewUrl" :src="previewUrl" @change="updateQuad" />
        <p v-if="!cleanEnabled" class="field-hint">已跳过清洗，将直接以原图识别；残缺或透视变形会显著降低命中率。</p>
      </div>
      <div v-if="busy" class="upload-progress" role="status">
        <div><span>{{ phase === 'hashing' ? '正在计算内容摘要与客户端预检' : phase === 'uploading' ? `正在上传图像字节 · ${progress}%` : '上传完成，正在读取任务创建结果' }}</span><span v-if="phase === 'uploading'" class="mono">{{ progress }}%</span></div>
        <progress :value="phase === 'uploading' || phase === 'processing' ? progress : undefined" max="100" />
        <small>进度仅表示实际上传字节；识别进度由任务状态单独呈现。</small>
      </div>
      <ErrorNotice v-if="error" :error="error" title="上传或预检未完成" compact />
      <div v-if="notice" class="notice" :class="{ 'notice-warning': result?.deduplicated }"><AppIcon :name="result?.deduplicated ? 'copy' : 'info'" :size="17" /><p>{{ notice }}</p></div>
      <div v-if="result" class="upload-result">
        <div><span>任务 ID</span><strong class="mono">{{ result.task_id ?? result.id }}</strong></div>
        <div><span>当前状态</span><strong>{{ result.status }}</strong></div>
        <div><span>request_id</span><strong class="mono">{{ requestId }}</strong></div>
        <div v-if="matchDecision"><span>数据库判定</span><strong>{{ matchDecision === 'DB_HIT' ? '命中数据库' : matchDecision === 'DB_MISS' ? '未命中数据库' : matchDecision }}</strong></div>
        <div v-if="matchedPattern"><span>命中纹样</span><strong class="mono">{{ matchedPattern.code ?? matchedPattern.pattern_code ?? '—' }} {{ matchedPattern.name ?? matchedPattern.pattern_name ?? '' }}</strong></div>
        <div v-if="result.intake_draft_id"><span>待入库草稿</span><strong class="mono">{{ shortId(result.intake_draft_id) }} · {{ result.intake_draft_status ?? '' }}</strong></div>
        <RouterLink class="button button-secondary button-small" :to="{ name: 'task-detail', params: { taskId: result.task_id ?? result.id } }">查看任务<AppIcon name="arrow" :size="15" /></RouterLink>
      </div>
      <div class="button-row">
        <button class="button button-primary" type="button" :disabled="!canSubmit" @click="submit"><AppIcon name="upload" :size="17" />创建识别任务</button>
        <RouterLink v-if="result?.intake_draft_id" class="button button-secondary" :to="{ name: 'intake-drafts', query: { draft: result.intake_draft_id } }"><AppIcon name="import" :size="17" />查看待入库草稿</RouterLink>
        <button v-if="file" class="button button-ghost" type="button" :disabled="busy" @click="reset">清除选择</button>
      </div>
    </div>
  </section>
</template>

<style scoped>
.upload-drop { display: flex; min-height: 116px; align-items: center; justify-content: center; gap: 15px; padding: 20px; border: 1px dashed #33415b; border-radius: 10px; background: rgba(112, 130, 239, .025); cursor: pointer; text-align: left; transition: border-color 150ms, background 150ms; }
.upload-drop:hover,
.upload-drop:focus-within { border-color: var(--indigo); background: var(--indigo-dim); }
.upload-drop-active { justify-content: flex-start; border-style: solid; }
.upload-symbol { display: inline-flex; width: 46px; height: 46px; flex: 0 0 auto; align-items: center; justify-content: center; color: var(--indigo); border: 1px solid var(--line-bright); border-radius: 10px; background: var(--indigo-dim); }
.upload-drop > span:last-child { display: flex; min-width: 0; flex-direction: column; gap: 7px; }
.upload-drop strong { font-size: 13px; font-weight: 570; overflow-wrap: anywhere; }
.upload-drop small { color: var(--muted); font-size: 11px; line-height: 1.6; }
.hash-row { display: flex; align-items: center; gap: 10px; color: var(--muted); font-size: 10px; }
.hash-row code { min-width: 0; flex: 1; overflow: hidden; color: var(--text-soft); text-overflow: ellipsis; white-space: nowrap; }
.hash-row .icon-button { width: 32px; height: 32px; }
.clean-block { display: flex; flex-direction: column; gap: 12px; padding: 14px; border: 1px solid var(--line); border-radius: 10px; background: rgba(112, 130, 239, .02); }
.clean-head { display: flex; align-items: flex-start; justify-content: space-between; gap: 14px; }
.clean-head > div { display: flex; min-width: 0; flex-direction: column; gap: 5px; }
.clean-head strong { font-size: 12px; font-weight: 570; }
.clean-head small { color: var(--muted); font-size: 10px; line-height: 1.6; }
.clean-switch { display: inline-flex; flex: 0 0 auto; align-items: center; gap: 6px; color: var(--text-soft); font-size: 10px; cursor: pointer; }
.clean-switch input { accent-color: var(--indigo); }
.clean-block .field-hint { margin: 0; }
.upload-progress > div { display: flex; justify-content: space-between; gap: 12px; margin-bottom: 8px; color: var(--text-soft); font-size: 11px; }
.upload-progress progress { width: 100%; height: 5px; border: 0; border-radius: 9px; overflow: hidden; background: var(--line); }
.upload-progress progress::-webkit-progress-bar { background: var(--line); }
.upload-progress progress::-webkit-progress-value { background: var(--indigo-strong); }
.upload-progress progress::-moz-progress-bar { background: var(--indigo-strong); }
.upload-progress small { display: block; margin-top: 8px; color: var(--muted); font-size: 10px; }
.upload-result { display: grid; grid-template-columns: 1.5fr .7fr 1.3fr auto; align-items: end; gap: 14px; padding: 14px; border: 1px solid rgba(111, 196, 160, .2); border-radius: 8px; background: rgba(111, 196, 160, .04); }
.upload-result > div { display: flex; min-width: 0; flex-direction: column; gap: 5px; }
.upload-result span { color: var(--muted); font-size: 9px; }
.upload-result strong { overflow: hidden; font-size: 10px; text-overflow: ellipsis; white-space: nowrap; }
@media (max-width: 900px) { .upload-result { grid-template-columns: 1fr 1fr; } }
</style>