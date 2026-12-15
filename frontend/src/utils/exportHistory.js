const prefix = 'minnan-tile-exports:'

function key(userId) {
  return `${prefix}${userId ?? 'current'}`
}

export function readExportHistory(userId) {
  try {
    const value = JSON.parse(localStorage.getItem(key(userId)) ?? '[]')
    return Array.isArray(value) ? value : []
  } catch {
    return []
  }
}

export function rememberExport(userId, data, context = {}) {
  const exportId = data?.export_id ?? data?.id
  if (!exportId) return null
  const record = {
    export_id: exportId,
    format: data.format ?? context.format,
    status: data.status ?? 'CREATED',
    created_at: data.created_at ?? new Date().toISOString(),
    expires_at: data.expires_at ?? null,
    scope: context.scope ?? data.scope ?? {},
    include: context.include ?? data.include ?? {},
    request_id: context.requestId ?? null
  }
  const items = [record, ...readExportHistory(userId).filter(item => item.export_id !== exportId)].slice(0, 50)
  try { localStorage.setItem(key(userId), JSON.stringify(items)) } catch { return record }
  return record
}

export function updateExportHistory(userId, exportId, data) {
  const items = readExportHistory(userId)
  const index = items.findIndex(item => item.export_id === exportId)
  if (index < 0) return
  items[index] = { ...items[index], ...data, export_id: exportId }
  try { localStorage.setItem(key(userId), JSON.stringify(items)) } catch { return }
}

export function forgetExport(userId, exportId) {
  const items = readExportHistory(userId).filter(item => item.export_id !== exportId)
  try { localStorage.setItem(key(userId), JSON.stringify(items)) } catch { return }
}