import { request, upload } from './client.js'

export const authApi = {
  login: body => request('/auth/login', { method: 'POST', body, idempotency: false }),
  register: body => request('/auth/register', { method: 'POST', body, idempotency: false }),
  logout: () => request('/auth/logout', { method: 'POST', idempotency: false }),
  me: () => request('/auth/me'),
  changePassword: body => request('/auth/change-password', { method: 'POST', body, idempotency: false })
}

export const tasksApi = {
  list: query => request('/tasks', { query }),
  get: id => request(`/tasks/${id}`),
  create: (form, idempotency, onProgress) => upload('/tasks', form, { idempotency, onProgress }),
  assign: (id, body) => request(`/tasks/${id}/assign`, { method: 'POST', body }),
  release: (id, body) => request(`/tasks/${id}/release`, { method: 'POST', body }),
  cancel: (id, body) => request(`/tasks/${id}/cancel`, { method: 'POST', body }),
  retry: (id, body) => request(`/tasks/${id}/retry`, { method: 'POST', body }),
  archive: (id, body) => request(`/tasks/${id}/archive`, { method: 'POST', body }),
  attempts: (id, query) => request(`/tasks/${id}/attempts`, { query }),
  attempt: (id, attemptId) => request(`/tasks/${id}/attempts/${attemptId}`),
  versions: (id, query) => request(`/tasks/${id}/versions`, { query }),
  version: (id, versionId) => request(`/tasks/${id}/versions/${versionId}`),
  createVersion: (id, body, idempotency) => request(`/tasks/${id}/versions`, { method: 'POST', body, idempotency }),
  preview: (id, body, idempotency) => request(`/tasks/${id}/previews`, { method: 'POST', body, idempotency }),
  suggestPerspective: (id, body = {}) => request(`/tasks/${id}/perspective-suggestions`, { method: 'POST', body }),
  undo: (id, body) => request(`/tasks/${id}/undo`, { method: 'POST', body }),
  redo: (id, body) => request(`/tasks/${id}/redo`, { method: 'POST', body }),
  reidentify: (id, body, idempotency) => request(`/tasks/${id}/reidentify`, { method: 'POST', body, idempotency }),
  confirm: (id, body, idempotency) => request(`/tasks/${id}/confirm`, { method: 'POST', body, idempotency })
}

export const reviewApi = {
  queue: query => request('/review-queue', { query }),
  start: (id, body) => request(`/tasks/${id}/start`, { method: 'POST', body }),
  workPackage: id => request(`/tasks/${id}/work-package`)
}

export const intakeDraftsApi = {
  list: query => request('/intake-drafts', { query }),
  get: id => request(`/intake-drafts/${id}`),
  approve: (id, body) => request(`/intake-drafts/${id}/approve`, { method: 'POST', body }),
  reject: (id, body) => request(`/intake-drafts/${id}/reject`, { method: 'POST', body })
}

export const searchApi = {
  text: body => request('/search/text', { method: 'POST', body, idempotency: false })
}

export const patternsApi = {
  list: query => request('/patterns', { query }),
  get: id => request(`/patterns/${id}`),
  create: body => request('/patterns', { method: 'POST', body }),
  update: (id, body) => request(`/patterns/${id}`, { method: 'PATCH', body }),
  remove: id => request(`/patterns/${id}`, { method: 'DELETE' }),
  aliases: (id, query) => request(`/patterns/${id}/aliases`, { query }),
  addAlias: (id, body) => request(`/patterns/${id}/aliases`, { method: 'POST', body }),
  removeAlias: id => request(`/pattern-aliases/${id}`, { method: 'DELETE' })
}

export const samplesApi = {
  list: query => request('/samples', { query }),
  get: id => request(`/samples/${id}`),
  update: (id, body) => request(`/samples/${id}`, { method: 'PATCH', body }),
  labels: (id, body, idempotency) => request(`/samples/${id}/labels`, { method: 'PUT', body, idempotency }),
  reject: (id, body) => request(`/samples/${id}/reject`, { method: 'POST', body }),
  remove: id => request(`/samples/${id}`, { method: 'DELETE' })
}

export const importsApi = {
  uploadMapping: (form, idempotency) => request('/sample-imports/mappings', { method: 'POST', body: form, idempotency }),
  validate: body => request('/sample-imports/validate', { method: 'POST', body }),
  get: id => request(`/sample-imports/${id}`),
  issues: (id, query) => request(`/sample-imports/${id}/issues`, { query }),
  commit: (id, body, idempotency) => request(`/sample-imports/${id}/commit`, { method: 'POST', body, idempotency }),
  cancel: (id, body = {}, idempotency) => request(`/sample-imports/${id}/cancel`, { method: 'POST', body, idempotency })
}

export const modelsApi = {
  list: query => request('/models', { query }),
  get: id => request(`/models/${id}`),
  build: (body, idempotency) => request('/models/build', { method: 'POST', body, idempotency }),
  import: (form, idempotency) => request('/models/import', { method: 'POST', body: form, idempotency }),
  validate: (id, body = {}, idempotency) => request(`/models/${id}/validate`, { method: 'POST', body, idempotency }),
  publish: (id, body = {}, idempotency) => request(`/models/${id}/publish`, { method: 'POST', body, idempotency }),
  retire: (id, body = {}, idempotency) => request(`/models/${id}/retire`, { method: 'POST', body, idempotency }),
  rollback: (body, idempotency) => request('/models/rollback', { method: 'POST', body, idempotency })
}

export const configsApi = {
  list: query => request('/configs', { query }),
  get: id => request(`/configs/${id}`),
  create: (body, idempotency) => request('/configs', { method: 'POST', body, idempotency }),
  update: (id, body, idempotency) => request(`/configs/${id}`, { method: 'PATCH', body, idempotency }),
  validate: (id, body = {}, idempotency) => request(`/configs/${id}/validate`, { method: 'POST', body, idempotency }),
  publish: (id, body = {}, idempotency) => request(`/configs/${id}/publish`, { method: 'POST', body, idempotency }),
  retire: (id, body = {}, idempotency) => request(`/configs/${id}/retire`, { method: 'POST', body, idempotency })
}

export const usersApi = {
  list: query => request('/users', { query }),
  get: id => request(`/users/${id}`),
  create: body => request('/users', { method: 'POST', body }),
  update: (id, body) => request(`/users/${id}`, { method: 'PATCH', body }),
  resetPassword: (id, body) => request(`/users/${id}/password-reset`, { method: 'POST', body }),
  revoke: id => request(`/users/${id}/sessions/revoke`, { method: 'POST', body: {} })
}

export const auditApi = {
  list: query => request('/audit-logs', { query })
}

export const monitoringApi = {
  overview: () => request('/monitoring/overview'),
  metrics: () => request('/monitoring/metrics')
}

export const exportsApi = {
  create: (body, idempotency) => request('/exports', { method: 'POST', body, idempotency }),
  get: id => request(`/exports/${id}`),
  remove: id => request(`/exports/${id}`, { method: 'DELETE' })
}