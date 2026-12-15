import { computed, ref } from 'vue'
import { validatePolygon, validateQuad, validateRect } from '../utils/review.js'

function clone(value) {
  return JSON.parse(JSON.stringify(value))
}

export function toReviewOperation(operation) {
  if (!operation || typeof operation !== 'object') throw new Error('操作必须是对象')
  const result = { type: operation.type }
  if (operation.type === 'crop_rect') {
    validateRect(operation.rect)
    result.rect = clone(operation.rect)
  } else if (operation.type === 'rotate') {
    const angle = Number(operation.angle_degrees)
    if (!Number.isFinite(angle)) throw new Error('旋转角度必须是有限数值')
    result.angle_degrees = angle
    result.expand_canvas = operation.expand_canvas !== false
  } else if (operation.type === 'rotate_90') {
    const turns = Number(operation.quarter_turns)
    if (!Number.isInteger(turns)) throw new Error('90° 步进必须是整数')
    result.quarter_turns = ((turns % 4) + 4) % 4
  } else if (operation.type === 'mask_rect') {
    if (!['keep', 'remove'].includes(operation.mode)) throw new Error('遮罩模式必须为 keep 或 remove')
    validateRect(operation.rect)
    result.mode = operation.mode
    result.rect = clone(operation.rect)
  } else if (operation.type === 'mask_polygon') {
    if (!['keep', 'remove'].includes(operation.mode)) throw new Error('遮罩模式必须为 keep 或 remove')
    validatePolygon(operation.points)
    result.mode = operation.mode
    result.points = clone(operation.points)
  } else if (operation.type === 'perspective_rectify') {
    validateQuad(operation.source_quad)
    result.source_quad = clone(operation.source_quad)
    const width = Number(operation.output_size?.width)
    const height = Number(operation.output_size?.height)
    if (!Number.isInteger(width) || !Number.isInteger(height) || width <= 0 || height <= 0) throw new Error('透视输出尺寸必须是正整数像素')
    result.output_size = { width, height }
    result.interpolation = operation.interpolation ?? 'bilinear'
    result.border_mode = operation.border_mode ?? 'constant'
  } else if (operation.type === 'perspective_suggestion_applied') {
    if (!operation.suggestion_id) throw new Error('缺少透视建议 ID')
    validateQuad(operation.source_quad)
    result.suggestion_id = operation.suggestion_id
    result.source_quad = clone(operation.source_quad)
  } else {
    throw new Error(`不支持的 review.v1 操作类型：${operation.type}`)
  }
  return result
}

export function useOperationChain() {
  const operations = ref([])
  const redoOperations = ref([])
  const canUndo = computed(() => operations.value.length > 0)
  const canRedo = computed(() => redoOperations.value.length > 0)

  function push(operation) {
    operations.value.push(toReviewOperation(operation))
    redoOperations.value = []
  }

  function undo() {
    if (!canUndo.value) return null
    const operation = operations.value.pop()
    redoOperations.value.push(operation)
    return operation
  }

  function redo() {
    if (!canRedo.value) return null
    const operation = redoOperations.value.pop()
    operations.value.push(operation)
    return operation
  }

  function remove(index) {
    if (index < 0 || index >= operations.value.length) return
    operations.value.splice(index, 1)
    redoOperations.value = []
  }

  function reset() {
    operations.value = []
    redoOperations.value = []
  }

  return { operations, redoOperations, canUndo, canRedo, push, undo, redo, remove, reset }
}