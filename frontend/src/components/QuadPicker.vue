<script setup>
import { onBeforeUnmount, reactive, ref, watch } from 'vue'

const props = defineProps({
  src: { type: String, required: true }
})
const emit = defineEmits(['change'])

const canvas = ref(null)
const failed = ref(false)
const points = reactive([
  { x: 0.06, y: 0.06 },
  { x: 0.94, y: 0.06 },
  { x: 0.94, y: 0.94 },
  { x: 0.06, y: 0.94 }
])
const labels = ['左上', '右上', '右下', '左下']
const view = { width: 0, height: 0 }
let image = null
let context = null
let dragging = -1

function emitChange() {
  emit('change', points.map(point => [Number(point.x.toFixed(5)), Number(point.y.toFixed(5))]))
}

function draw() {
  if (!context) return
  const { width, height } = view
  context.clearRect(0, 0, width, height)
  if (image) context.drawImage(image, 0, 0, width, height)

  context.beginPath()
  context.rect(0, 0, width, height)
  context.moveTo(points[0].x * width, points[0].y * height)
  for (let index = 1; index < points.length; index += 1) {
    context.lineTo(points[index].x * width, points[index].y * height)
  }
  context.closePath()
  context.fillStyle = 'rgba(6, 10, 18, 0.55)'
  context.fill('evenodd')

  context.beginPath()
  context.moveTo(points[0].x * width, points[0].y * height)
  for (let index = 1; index < points.length; index += 1) {
    context.lineTo(points[index].x * width, points[index].y * height)
  }
  context.closePath()
  context.strokeStyle = '#7082ef'
  context.lineWidth = 2
  context.stroke()

  points.forEach((point, index) => {
    const x = point.x * width
    const y = point.y * height
    context.beginPath()
    context.arc(x, y, 7, 0, Math.PI * 2)
    context.fillStyle = '#f4f7ff'
    context.fill()
    context.strokeStyle = '#7082ef'
    context.lineWidth = 2
    context.stroke()
  })
}

function measure() {
  if (!image || !canvas.value) return
  const hostWidth = canvas.value.parentElement?.clientWidth || 480
  const scale = Math.min(Math.max(hostWidth, 240) / image.width, 320 / image.height)
  view.width = Math.max(1, Math.round(image.width * scale))
  view.height = Math.max(1, Math.round(image.height * scale))
  const ratio = window.devicePixelRatio || 1
  canvas.value.width = Math.round(view.width * ratio)
  canvas.value.height = Math.round(view.height * ratio)
  canvas.value.style.width = `${view.width}px`
  canvas.value.style.height = `${view.height}px`
  context = canvas.value.getContext('2d')
  context.setTransform(ratio, 0, 0, ratio, 0, 0)
  draw()
}

function load(source) {
  failed.value = false
  if (!source) return
  const bitmap = new Image()
  bitmap.onload = () => {
    image = bitmap
    measure()
    emitChange()
  }
  bitmap.onerror = () => {
    failed.value = true
    image = null
  }
  bitmap.src = source
}

function pointAt(event) {
  if (!canvas.value) return -1
  const rect = canvas.value.getBoundingClientRect()
  const x = ((event.clientX - rect.left) / rect.width) * view.width
  const y = ((event.clientY - rect.top) / rect.height) * view.height
  let nearest = -1
  let best = 24
  points.forEach((point, index) => {
    const distance = Math.hypot(point.x * view.width - x, point.y * view.height - y)
    if (distance < best) {
      best = distance
      nearest = index
    }
  })
  return nearest
}

function startDrag(event) {
  dragging = pointAt(event)
  if (dragging < 0) return
  canvas.value.setPointerCapture?.(event.pointerId)
  event.preventDefault()
}

function moveDrag(event) {
  if (dragging < 0 || !canvas.value) return
  const rect = canvas.value.getBoundingClientRect()
  points[dragging].x = Math.min(1, Math.max(0, (event.clientX - rect.left) / rect.width))
  points[dragging].y = Math.min(1, Math.max(0, (event.clientY - rect.top) / rect.height))
  draw()
  emitChange()
  event.preventDefault()
}

function endDrag(event) {
  if (dragging < 0) return
  dragging = -1
  canvas.value?.releasePointerCapture?.(event.pointerId)
}

function updateCoordinate(index, axis, event) {
  const value = Number(event.target.value)
  points[index][axis] = Number.isFinite(value) ? Math.min(1, Math.max(0, value)) : 0
  draw()
  emitChange()
}

function resetQuad() {
  const defaults = [[0.06, 0.06], [0.94, 0.06], [0.94, 0.94], [0.06, 0.94]]
  defaults.forEach(([x, y], index) => {
    points[index].x = x
    points[index].y = y
  })
  draw()
  emitChange()
}

function handleResize() {
  if (image) measure()
}

watch(() => props.src, load, { immediate: true })
window.addEventListener('resize', handleResize)
onBeforeUnmount(() => window.removeEventListener('resize', handleResize))
</script>

<template>
  <div class="quad-picker">
    <div class="quad-stage">
      <canvas
        ref="canvas"
        role="img"
        aria-label="花砖四角标注画布"
        @pointerdown="startDrag"
        @pointermove="moveDrag"
        @pointerup="endDrag"
        @pointercancel="endDrag"
      />
      <p v-if="failed" class="quad-failed">浏览器无法预览该格式，请更换为 JPEG 或 PNG 后再框选四角</p>
    </div>
    <div class="quad-grid">
      <div v-for="(point, index) in points" :key="labels[index]" class="quad-row">
        <span>{{ labels[index] }}</span>
        <label>x <input :value="point.x" type="number" min="0" max="1" step="0.001" @change="updateCoordinate(index, 'x', $event)" /></label>
        <label>y <input :value="point.y" type="number" min="0" max="1" step="0.001" @change="updateCoordinate(index, 'y', $event)" /></label>
      </div>
      <button class="button button-ghost button-small quad-reset" type="button" @click="resetQuad">重置四角</button>
    </div>
  </div>
</template>

<style scoped>
.quad-picker { display: flex; flex-direction: column; gap: 12px; }
.quad-stage { display: flex; min-height: 140px; align-items: center; justify-content: center; padding: 10px; border: 1px solid var(--line); border-radius: 10px; background: #080d15; }
.quad-stage canvas { max-width: 100%; border-radius: 4px; cursor: crosshair; touch-action: none; }
.quad-failed { margin: 0; color: var(--muted); font-size: 11px; }
.quad-grid { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 7px 16px; }
.quad-row { display: grid; grid-template-columns: 34px 1fr 1fr; align-items: center; gap: 7px; color: var(--muted); font-size: 9px; }
.quad-row label { display: flex; align-items: center; gap: 4px; }
.quad-row input { width: 100%; min-width: 0; height: 32px; padding: 5px; color: var(--text-soft); border: 1px solid var(--line); border-radius: 5px; background: #0b1220; font-family: Consolas, monospace; font-size: 10px; }
.quad-reset { align-self: end; justify-self: start; }
@media (max-width: 720px) { .quad-grid { grid-template-columns: 1fr; } }
</style>