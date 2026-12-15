import { API_BASE, UPLOAD_TIMEOUT_MS } from '../constants.js'

// 公开认证端点的 401 属于正常的凭据/会话探测结果，不应视为全局会话失效。
const PUBLIC_AUTH_PATHS = new Set(['/auth/login', '/auth/me', '/auth/register'])

function shouldEmitSessionExpired(status, path) {
  return status === 401 && !PUBLIC_AUTH_PATHS.has(path)
}

export class ApiError extends Error {
  constructor(message, options = {}) {
    super(message)
    this.name = 'ApiError'
    this.status = options.status ?? 0
    this.code = options.code ?? 'NETWORK_ERROR'
    this.details = options.details ?? null
    this.requestId = options.requestId ?? null
    this.payload = options.payload ?? null
  }
}

export function createRequestId() {
  if (globalThis.crypto?.randomUUID) return globalThis.crypto.randomUUID()
  return '10000000-1000-4000-8000-100000000000'.replace(/[018]/g, value => {
    const number = Number(value)
    return (number ^ (globalThis.crypto?.getRandomValues?.(new Uint32Array(1))[0] ?? Math.random() * 16) & 15 >> number / 4).toString(16)
  })
}

function buildUrl(path, query) {
  const url = new URL(`${API_BASE}${path}`, window.location.origin)
  Object.entries(query ?? {}).forEach(([key, value]) => {
    if (value === undefined || value === null || value === '') return
    if (Array.isArray(value)) value.forEach(item => url.searchParams.append(key, item))
    else url.searchParams.set(key, String(value))
  })
  return `${url.pathname}${url.search}`
}

async function parseResponse(response) {
  if (response.status === 204) return null
  const type = response.headers.get('content-type') ?? ''
  if (type.includes('application/json')) return response.json()
  const text = await response.text()
  return text ? { message: text } : null
}

function errorFrom(response, payload, requestId) {
  const error = payload?.error ?? {}
  return new ApiError(error.message ?? payload?.message ?? `请求失败（HTTP ${response.status}）`, {
    status: response.status,
    code: error.code ?? `HTTP_${response.status}`,
    details: error.details,
    requestId: payload?.request_id ?? response.headers?.get?.('X-Request-ID') ?? response.getResponseHeader?.('X-Request-ID') ?? requestId,
    payload
  })
}

export async function request(path, options = {}) {
  const method = (options.method ?? 'GET').toUpperCase()
  const requestId = options.requestId ?? createRequestId()
  const headers = new Headers(options.headers)
  headers.set('Accept', 'application/json')
  headers.set('X-Request-ID', requestId)
  const mutating = ['POST', 'PUT', 'PATCH'].includes(method)
  if (mutating && options.idempotency !== false) {
    headers.set('Idempotency-Key', typeof options.idempotency === 'string' ? options.idempotency : createRequestId())
  }
  let body = options.body
  if (body !== undefined && !(body instanceof FormData) && !(body instanceof Blob)) {
    headers.set('Content-Type', 'application/json')
    body = JSON.stringify(body)
  }
  let response
  try {
    response = await fetch(buildUrl(path, options.query), {
      method,
      headers,
      body,
      credentials: 'include',
      signal: options.signal
    })
  } catch (error) {
    if (error.name === 'AbortError') throw error
    throw new ApiError('无法连接 API 服务，请确认后端已启动且同源代理可用', { requestId })
  }
  const payload = await parseResponse(response)
  const responseRequestId = payload?.request_id ?? response.headers.get('X-Request-ID') ?? requestId
  if (!response.ok) {
    const error = errorFrom(response, payload, requestId)
    if (shouldEmitSessionExpired(response.status, path)) {
      window.dispatchEvent(new CustomEvent('session-expired', { detail: error }))
    }
    throw error
  }
  return {
    data: payload?.data ?? payload,
    requestId: responseRequestId,
    status: response.status,
    replayed: response.headers.get('Idempotent-Replay') === 'true',
    headers: response.headers
  }
}

export function upload(path, form, options = {}) {
  return new Promise((resolve, reject) => {
    const requestId = createRequestId()
    const xhr = new XMLHttpRequest()
    xhr.open('POST', buildUrl(path, options.query))
    xhr.withCredentials = true
    xhr.timeout = options.timeout ?? UPLOAD_TIMEOUT_MS
    xhr.setRequestHeader('Accept', 'application/json')
    xhr.setRequestHeader('X-Request-ID', requestId)
    xhr.setRequestHeader('Idempotency-Key', typeof options.idempotency === 'string' ? options.idempotency : createRequestId())
    xhr.upload.onprogress = event => {
      if (event.lengthComputable) options.onProgress?.(Math.round(event.loaded / event.total * 100), event.loaded, event.total)
    }
    xhr.onerror = () => reject(new ApiError('网络连接中断，上传未完成，请使用同一文件重试', { requestId }))
    xhr.ontimeout = () => reject(new ApiError('上传请求超时，请检查服务状态后重试', { code: 'REQUEST_TIMEOUT', requestId }))
    xhr.onabort = () => reject(new DOMException('上传已取消', 'AbortError'))
    xhr.onload = () => {
      let payload = null
      try { payload = xhr.responseText ? JSON.parse(xhr.responseText) : null } catch { payload = { message: xhr.responseText } }
      const responseRequestId = payload?.request_id ?? xhr.getResponseHeader('X-Request-ID') ?? requestId
      if (xhr.status < 200 || xhr.status >= 300) {
        const error = errorFrom(xhr, payload, requestId)
        if (shouldEmitSessionExpired(xhr.status, path)) window.dispatchEvent(new CustomEvent('session-expired', { detail: error }))
        reject(error)
        return
      }
      options.onProgress?.(100)
      resolve({
        data: payload?.data ?? payload,
        requestId: responseRequestId,
        status: xhr.status,
        replayed: xhr.getResponseHeader('Idempotent-Replay') === 'true'
      })
    }
    options.signal?.addEventListener('abort', () => xhr.abort(), { once: true })
    xhr.send(form)
  })
}

export async function download(path, options = {}) {
  const requestId = createRequestId()
  let response
  try {
    response = await fetch(buildUrl(path, options.query), {
      method: 'GET',
      credentials: 'include',
      headers: { 'X-Request-ID': requestId },
      signal: options.signal
    })
  } catch (error) {
    if (error.name === 'AbortError') throw error
    throw new ApiError('无法连接 API 服务，下载未开始', { requestId })
  }
  if (!response.ok) {
    const payload = await parseResponse(response)
    if (shouldEmitSessionExpired(response.status, path)) window.dispatchEvent(new CustomEvent('session-expired'))
    throw errorFrom(response, payload, requestId)
  }
  return {
    blob: await response.blob(),
    filename: response.headers.get('Content-Disposition')?.match(/filename\*?=(?:UTF-8''|")?([^";]+)/i)?.[1],
    requestId: response.headers.get('X-Request-ID') ?? requestId
  }
}

export function assetUrl(assetId) {
  return assetId ? `${API_BASE}/assets/${encodeURIComponent(assetId)}/content` : ''
}

export function saveBlob(blob, filename) {
  const url = URL.createObjectURL(blob)
  const anchor = document.createElement('a')
  anchor.href = url
  anchor.download = decodeURIComponent(filename ?? 'minnan-archive-export')
  document.body.appendChild(anchor)
  anchor.click()
  anchor.remove()
  window.setTimeout(() => URL.revokeObjectURL(url), 1000)
}