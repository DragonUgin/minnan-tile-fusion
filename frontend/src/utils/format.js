import { DEFAULT_PAGE_SIZE } from '../constants.js'

export const statusLabels = {
  UPLOADED: '已上传',
  RECOGNIZING: '识别中',
  REVIEW_QUEUED: '待复核',
  REVIEWING: '复核中',
  RECOGNIZING_REVISION: '修订识别中',
  COMPLETED: '已完成',
  FAILED: '失败',
  CANCELLED: '已取消',
  ARCHIVED: '已归档'
}

export const roleLabels = {
  admin: '管理员',
  reviewer: '复核员',
  user: '普通用户'
}

export function formatDate(value) {
  if (!value) return '—'
  const date = new Date(value)
  return Number.isNaN(date.getTime()) ? String(value) : new Intl.DateTimeFormat('zh-CN', {
    year: 'numeric', month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', hour12: false
  }).format(date)
}

export function formatBytes(value) {
  const bytes = Number(value)
  if (!Number.isFinite(bytes)) return '—'
  if (bytes < 1024) return `${bytes} B`
  const units = ['KiB', 'MiB', 'GiB']
  let size = bytes / 1024
  let index = 0
  while (size >= 1024 && index < units.length - 1) {
    size /= 1024
    index += 1
  }
  return `${size.toFixed(size >= 10 ? 1 : 2)} ${units[index]}`
}

export function formatNumber(value, digits = 4) {
  if (value === null || value === undefined || value === '') return '—'
  const number = Number(value)
  return Number.isFinite(number) ? number.toFixed(digits) : String(value)
}

export function shortId(value, length = 8) {
  return value ? String(value).slice(0, length) : '—'
}

export function resourceId(resource, kind = '') {
  return resource?.[`${kind}_id`] ?? resource?.id ?? resource?.task_id ?? resource?.version_id ?? resource?.attempt_id ?? null
}

export function listOf(payload) {
  const source = payload?.data ?? payload ?? {}
  return {
    items: source.items ?? source.results ?? [],
    page: Number(source.page ?? 1),
    pageSize: Number(source.page_size ?? DEFAULT_PAGE_SIZE),
    total: Number(source.total ?? source.items?.length ?? 0)
  }
}

export function errorText(error) {
  return [error?.code, error?.requestId && `request_id: ${error.requestId}`].filter(Boolean).join(' · ')
}