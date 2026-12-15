<script setup>
import { onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { Canvas, Circle, FabricImage, Line, Rect } from 'fabric'
import { assetUrl } from '../api/client.js'
import { normalizePoint, normalizeRect, validatePolygon } from '../utils/review.js'

const props = defineProps({
  assetId: { type: String, default: '' },
  tool: { type: String, default: 'select' },
  disabled: Boolean
})
const emit = defineEmits(['operation', 'quad-change', 'loaded', 'error'])
const container = ref(null)
const canvasElement = ref(null)
const loading = ref(false)
const loadError = ref(false)
let canvas
let baseImage
let baseWidth = 960
let baseHeight = 640
let drawing = false
let startPoint = null
let activeRect = null
let polygonPoints = []
let polygonObjects = []
let quadControls = []
let quadLines = []
let annotations = []

function pointer(event) {
  return canvas.getScenePoint(event.e)
}

function removeObjects(objects) {
  objects.forEach(object => canvas?.remove(object))
}

function clearPolygon() {
  removeObjects(polygonObjects)
  polygonObjects = []
  polygonPoints = []
}

function clearQuad() {
  removeObjects([...quadControls, ...quadLines])
  quadControls = []
  quadLines = []
}

function clearAnnotations() {
  clearPolygon()
  clearQuad()
  removeObjects(annotations)
  annotations = []
  activeRect = null
  drawing = false
  canvas?.requestRenderAll()
}

function colorForTool() {
  if (props.tool.includes('remove')) return '#d98b67'
  if (props.tool === 'crop') return '#eef2fb'
  return '#8290ff'
}

function onMouseDown(event) {
  if (props.disabled || !baseImage) return
  if (props.tool.startsWith('polygon-')) {
    if (event.target) return
    addPolygonPoint(pointer(event))
    return
  }
  if (!['crop', 'mask-keep', 'mask-remove'].includes(props.tool) || event.target) return
  const point = pointer(event)
  drawing = true
  startPoint = point
  activeRect = new Rect({
    left: point.x,
    top: point.y,
    width: 0,
    height: 0,
    fill: `${colorForTool()}18`,
    stroke: colorForTool(),
    strokeWidth: 1.5,
    strokeDashArray: [7, 5],
    strokeUniform: true,
    selectable: false,
    evented: false
  })
  canvas.add(activeRect)
}

function onMouseMove(event) {
  if (!drawing || !activeRect) return
  const point = pointer(event)
  const x = Math.max(0, Math.min(baseWidth, point.x))
  const y = Math.max(0, Math.min(baseHeight, point.y))
  activeRect.set({
    left: Math.min(startPoint.x, x),
    top: Math.min(startPoint.y, y),
    width: Math.abs(x - startPoint.x),
    height: Math.abs(y - startPoint.y)
  })
  canvas.requestRenderAll()
}

function onMouseUp() {
  if (!drawing || !activeRect) return
  drawing = false
  if (activeRect.width < 4 || activeRect.height < 4) {
    canvas.remove(activeRect)
    activeRect = null
    canvas.requestRenderAll()
    return
  }
  try {
    const rect = normalizeRect(activeRect, baseWidth, baseHeight)
    if (props.tool === 'crop') emit('operation', { type: 'crop_rect', rect })
    else emit('operation', { type: 'mask_rect', mode: props.tool === 'mask-keep' ? 'keep' : 'remove', rect })
    annotations.push(activeRect)
    activeRect.evented = false
    activeRect.selectable = false
  } catch (error) {
    emit('error', error)
    canvas.remove(activeRect)
  }
  activeRect = null
  canvas.requestRenderAll()
}

function addPolygonPoint(point) {
  const x = Math.max(0, Math.min(baseWidth, point.x))
  const y = Math.max(0, Math.min(baseHeight, point.y))
  polygonPoints.push({ x, y })
  const color = colorForTool()
  const dot = new Circle({ left: x, top: y, radius: 4, originX: 'center', originY: 'center', fill: color, selectable: false, evented: false })
  polygonObjects.push(dot)
  canvas.add(dot)
  if (polygonPoints.length > 1) {
    const previous = polygonPoints[polygonPoints.length - 2]
    const line = new Line([previous.x, previous.y, x, y], { stroke: color, strokeWidth: 1.6, strokeDashArray: [6, 4], selectable: false, evented: false })
    polygonObjects.push(line)
    canvas.add(line)
  }
  canvas.requestRenderAll()
}

function finishPolygon() {
  if (!props.tool.startsWith('polygon-')) return
  if (polygonPoints.length < 3) {
    emit('error', new Error('请至少单击三个顶点，再完成多边形'))
    return
  }
  try {
    const points = polygonPoints.map(point => normalizePoint(point, baseWidth, baseHeight))
    validatePolygon(points)
    const mode = props.tool === 'polygon-keep' ? 'keep' : 'remove'
    emit('operation', { type: 'mask_polygon', mode, points })
    if (polygonPoints.length > 2) {
      const first = polygonPoints[0]
      const last = polygonPoints[polygonPoints.length - 1]
      const line = new Line([last.x, last.y, first.x, first.y], { stroke: colorForTool(), strokeWidth: 1.6, selectable: false, evented: false })
      polygonObjects.push(line)
      canvas.add(line)
    }
    annotations.push(...polygonObjects)
    polygonObjects = []
    polygonPoints = []
    canvas.requestRenderAll()
  } catch (error) {
    emit('error', error)
  }
}

function updateQuadLines() {
  if (quadControls.length !== 4) return
  quadLines.forEach((line, index) => {
    const from = quadControls[index]
    const to = quadControls[(index + 1) % 4]
    line.set({ x1: from.left, y1: from.top, x2: to.left, y2: to.top })
    line.setCoords()
  })
  canvas.requestRenderAll()
}

function currentQuad() {
  if (quadControls.length !== 4) return null
  return quadControls.map(control => normalizePoint({ x: control.left, y: control.top }, baseWidth, baseHeight))
}

function setQuad(points) {
  if (!canvas || !Array.isArray(points) || points.length !== 4) return
  clearQuad()
  const pixels = points.map(point => ({ x: point.x * baseWidth, y: point.y * baseHeight }))
  pixels.forEach((point, index) => {
    const next = pixels[(index + 1) % 4]
    const line = new Line([point.x, point.y, next.x, next.y], { stroke: '#d98b67', strokeWidth: 2, strokeDashArray: [8, 4], selectable: false, evented: false })
    quadLines.push(line)
    canvas.add(line)
  })
  pixels.forEach((point, index) => {
    const control = new Circle({
      left: point.x,
      top: point.y,
      radius: 10,
      originX: 'center',
      originY: 'center',
      fill: '#11182a',
      stroke: '#f0aa82',
      strokeWidth: 3,
      hasControls: false,
      hasBorders: false,
      hoverCursor: 'move',
      quadIndex: index
    })
    control.on('moving', () => {
      control.left = Math.max(0, Math.min(baseWidth, control.left))
      control.top = Math.max(0, Math.min(baseHeight, control.top))
      updateQuadLines()
    })
    control.on('mouseup', () => emit('quad-change', currentQuad()))
    quadControls.push(control)
    canvas.add(control)
  })
  canvas.requestRenderAll()
  emit('quad-change', currentQuad())
}

function onDoubleClick(event) {
  if (props.tool.startsWith('polygon-')) {
    event.e.preventDefault()
    finishPolygon()
  }
}

function configureTool() {
  if (!canvas) return
  canvas.discardActiveObject()
  canvas.skipTargetFind = props.disabled || props.tool !== 'perspective'
  canvas.defaultCursor = props.tool === 'select' || props.tool === 'perspective' ? 'default' : 'crosshair'
  canvas.hoverCursor = props.tool === 'perspective' ? 'move' : 'default'
  if (drawing && activeRect) canvas.remove(activeRect)
  drawing = false
  activeRect = null
  if (!props.tool.startsWith('polygon-') && polygonPoints.length) clearPolygon()
  quadControls.forEach(control => { control.evented = !props.disabled && props.tool === 'perspective' })
  canvas.requestRenderAll()
}

async function loadImage() {
  if (!canvas) return
  clearAnnotations()
  baseImage = null
  canvas.clear()
  canvas.backgroundColor = '#080c13'
  loadError.value = false
  if (!props.assetId) return
  loading.value = true
  try {
    const image = await FabricImage.fromURL(assetUrl(props.assetId))
    if (!canvas || image.width === 0 || image.height === 0) throw new Error('图像尺寸无效')
    baseWidth = 960
    baseHeight = Math.max(1, Math.round(baseWidth * image.height / image.width))
    if (baseHeight > 780) {
      baseHeight = 780
      baseWidth = Math.round(baseHeight * image.width / image.height)
    }
    canvas.setDimensions({ width: baseWidth, height: baseHeight })
    canvas.setDimensions({ width: '100%', height: '100%' }, { cssOnly: true })
    container.value.style.aspectRatio = `${baseWidth} / ${baseHeight}`
    image.set({ left: 0, top: 0, selectable: false, evented: false })
    image.scaleX = baseWidth / image.width
    image.scaleY = baseHeight / image.height
    canvas.add(image)
    baseImage = image
    canvas.requestRenderAll()
    emit('loaded', { width: image.width, height: image.height })
  } catch (error) {
    loadError.value = true
    emit('error', new Error('Fabric 无法载入授权图像，请检查 API、资产权限和浏览器格式支持', { cause: error }))
  } finally {
    loading.value = false
  }
}

watch(() => props.assetId, loadImage)
watch(() => [props.tool, props.disabled], configureTool)

onMounted(() => {
  canvas = new Canvas(canvasElement.value, { selection: false, preserveObjectStacking: true, stopContextMenu: true })
  canvas.upperCanvasEl.tabIndex = 0
  canvas.upperCanvasEl.setAttribute('aria-label', '花砖复核画布：使用鼠标绘制选区，透视控制点可拖拽')
  canvas.upperCanvasEl.style.touchAction = 'none'
  canvas.on('mouse:down', onMouseDown)
  canvas.on('mouse:move', onMouseMove)
  canvas.on('mouse:up', onMouseUp)
  canvas.on('mouse:dblclick', onDoubleClick)
  configureTool()
  loadImage()
})

onBeforeUnmount(() => {
  if (canvas) canvas.dispose()
  canvas = null
})

defineExpose({ setQuad, getQuad: currentQuad, finishPolygon, clearAnnotations })
</script>

<template>
  <div class="review-canvas-wrap">
    <div ref="container" class="review-canvas-container" :class="{ 'canvas-disabled': disabled }">
      <canvas ref="canvasElement" />
      <div v-if="loading" class="canvas-status"><span class="spinner" /><span>正在载入 Fabric 画布</span></div>
      <div v-else-if="!assetId" class="canvas-status">未提供当前版本资产</div>
      <div v-else-if="loadError" class="canvas-status canvas-status-error">图像载入失败，请使用上方图像区域或检查 API</div>
    </div>
    <p class="canvas-help">{{ tool.startsWith('polygon-') ? '单击放置至少三个顶点，双击或点击“完成多边形”结束。' : tool === 'perspective' ? '按左上、右上、右下、左下顺序拖拽四个控制点；也可使用数值坐标微调。' : '所有坐标将在提交时相对当前输入画布转换为 [0,1] 标准化数值。' }}</p>
  </div>
</template>

<style scoped>
.review-canvas-wrap { min-width: 0; }
.review-canvas-container { position: relative; width: 100%; max-height: 78vh; margin: 0 auto; overflow: hidden; border: 1px solid var(--line); border-radius: 9px; background: #080c13; }
.review-canvas-container :deep(.canvas-container) { width: 100% !important; height: 100% !important; margin: 0 auto; }
.canvas-disabled { opacity: .72; }
.canvas-status { position: absolute; inset: 0; display: flex; align-items: center; justify-content: center; gap: 10px; padding: 20px; color: var(--muted); background: rgba(8, 12, 19, .86); font-size: 12px; }
.canvas-status-error { color: var(--red); }
.canvas-help { margin: 9px 0 0; color: var(--muted); font-size: 10px; line-height: 1.6; }
</style>