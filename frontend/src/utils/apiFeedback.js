export function notifySuccess(ui, message, response) {
  ui.notify(message, 'success', response?.requestId ? `request_id: ${response.requestId}` : '')
}

export function localError(message, code = 'VALIDATION_ERROR', requestId = null) {
  return Object.assign(new Error(message), { code, requestId })
}

export function showError(ui, error, target) {
  target.value = error
  ui.notifyError(error)
}

export function parseJsonObject(text, label = '', objectLabel = '请求体') {
  let value
  try {
    value = JSON.parse(text)
  } catch (error) {
    throw localError(`${label ? `${label} ` : ''}JSON 格式无效：${error.message}`, 'INVALID_JSON')
  }
  if (!value || typeof value !== 'object' || Array.isArray(value)) {
    throw localError(`${objectLabel}必须是 JSON 对象，不能是数组、字符串或空值`, 'INVALID_JSON_OBJECT')
  }
  return value
}

export function prettyJson(value) {
  if (value === null || value === undefined) return '—'
  try {
    return JSON.stringify(value, null, 2)
  } catch {
    return String(value)
  }
}