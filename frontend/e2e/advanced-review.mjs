/**
 * 高级复核 E2E（8 组场景）
 *
 * 使用 playwright-core 的 APIRequestContext 执行业务链路，并在关键步骤回到页面
 * 断言工作台/候选渲染。服务与临时库由 scripts/test-e2e.ps1 启动。
 *
 * 用法：node frontend/e2e/advanced-review.mjs <root> <baseUrl>
 */
import fs from 'node:fs'
import path from 'node:path'
import { chromium, request } from 'playwright-core'

const root = process.argv[2]
const baseUrl = process.argv[3] || 'http://127.0.0.1:8011'
if (!root) {
  console.error('缺少 E2E 临时根目录参数')
  process.exit(2)
}

const contextData = JSON.parse(fs.readFileSync(path.join(root, 'e2e-context.json'), 'utf8'))
const images = contextData.advanced_images || contextData.images || [contextData.image_path]
const exportsDir = path.join(root, 'exports')
const shotsDir = path.join(root, 'shots')
fs.mkdirSync(exportsDir, { recursive: true })
fs.mkdirSync(shotsDir, { recursive: true })

const results = []
let currentStep = 'init'
const key = prefix => `${prefix}-${Date.now()}-${Math.random().toString(16).slice(2)}`

const pass = (id, name, detail = '') => {
  results.push({ id, name, status: 'passed', detail })
  console.log(`PASS ${id} ${name}${detail ? ': ' + detail : ''}`)
}

function assert(condition, message) {
  if (!condition) throw new Error(message)
}

async function login(role) {
  const api = await request.newContext({ baseURL: baseUrl })
  const response = await api.post('/api/v1/auth/login', {
    data: {
      username: contextData.accounts[role].username,
      password: contextData.accounts[role].password
    }
  })
  assert(response.ok(), `${role} 登录失败: ${response.status()}`)
  return api
}

async function createTask(api, imagePath) {
  const response = await api.post('/api/v1/tasks', {
    headers: { 'Idempotency-Key': key('task') },
    multipart: {
      file: {
        name: path.basename(imagePath),
        mimeType: 'image/png',
        buffer: fs.readFileSync(imagePath)
      }
    }
  })
  const body = await response.json()
  assert(
    response.status() === 201,
    `创建任务失败: HTTP ${response.status()} code=${body?.error?.code || 'unknown'}`
  )
  assert(body.data.status === 'REVIEW_QUEUED', `任务状态不是 REVIEW_QUEUED: ${body.data.status}`)
  return body.data
}

async function taskDetail(api, taskId) {
  const response = await api.get(`/api/v1/tasks/${taskId}`)
  assert(response.ok(), `任务详情失败: ${response.status()}`)
  return (await response.json()).data
}

async function assign(api, taskId, reviewerId) {
  const detail = await taskDetail(api, taskId)
  const response = await api.post(`/api/v1/tasks/${taskId}/assign`, {
    data: { reviewer_id: reviewerId, expected_lock_version: detail.lock_version },
    headers: { 'Idempotency-Key': key('assign') }
  })
  assert(response.ok(), `分派失败: ${response.status()} ${await response.text()}`)
}

async function start(api, taskId) {
  const detail = await taskDetail(api, taskId)
  const response = await api.post(`/api/v1/tasks/${taskId}/start`, {
    data: { expected_lock_version: detail.lock_version },
    headers: { 'Idempotency-Key': key('start') }
  })
  assert(response.ok(), `开始复核失败: ${response.status()} ${await response.text()}`)
}

const CROP = { type: 'crop_rect', rect: { x: 0.1, y: 0.1, width: 0.8, height: 0.8 } }
const ROTATE90 = { type: 'rotate_90', quarter_turns: 1 }
const MASK_RECT = {
  type: 'mask_rect',
  mode: 'remove',
  rect: { x: 0.45, y: 0.45, width: 0.1, height: 0.1 }
}
const MASK_POLYGON = {
  type: 'mask_polygon',
  mode: 'keep',
  points: [[0.1, 0.1], [0.9, 0.1], [0.9, 0.9], [0.1, 0.9]]
}
const PERSPECTIVE = {
  type: 'perspective_rectify',
  source_quad: [[0.1, 0.1], [0.9, 0.1], [0.9, 0.9], [0.1, 0.9]],
  output_size: { width: 128, height: 128 }
}

let browser
try {
  const user = await login('user')
  const admin = await login('manager')
  const reviewer = await login('reviewer')

  // ---------------------------------------------------------------- 1
  currentStep = '1 上传/分派/开始'
  const taskA = await createTask(user, images[0])
  await assign(admin, taskA.task_id, contextData.reviewer_id)
  await start(reviewer, taskA.task_id)
  let task = await taskDetail(reviewer, taskA.task_id)
  assert(task.status === 'REVIEWING', `start 后状态应为 REVIEWING，实际 ${task.status}`)
  pass(1, '普通用户上传 → 管理员分派 → 复核员 start', `${taskA.task_id} lock=${task.lock_version}`)

  // ---------------------------------------------------------------- 2
  currentStep = '2 预览与派生版本'
  const baseVersion = task.current_asset_version_id
  const baseAttempt = task.current_attempt_id
  const previews = {
    crop: [CROP],
    rotate90: [ROTATE90],
    mask_rect: [MASK_RECT],
    mask_polygon: [MASK_POLYGON],
    perspective: [PERSPECTIVE]
  }
  for (const [name, operations] of Object.entries(previews)) {
    const response = await reviewer.post(`/api/v1/tasks/${taskA.task_id}/previews`, {
      data: { base_version_id: baseVersion, operations },
      headers: { 'Idempotency-Key': key(`preview-${name}`) }
    })
    const body = await response.json()
    assert(response.ok(), `${name} 预览失败: ${response.status()} ${JSON.stringify(body)}`)
    const data = body.data
    assert(data.preview_asset_id, `${name} 预览缺少 preview_asset_id`)
    assert(
      data.current_version_id === baseVersion,
      `${name} 预览改变了 current 版本: ${data.current_version_id} != ${baseVersion}`
    )
  }
  const afterPreviews = await taskDetail(reviewer, taskA.task_id)
  assert(
    afterPreviews.current_asset_version_id === baseVersion,
    '连续预览后 current 版本发生变化'
  )

  const combined = [CROP, ROTATE90, MASK_RECT, MASK_POLYGON, PERSPECTIVE]
  const versionResponse = await reviewer.post(`/api/v1/tasks/${taskA.task_id}/versions`, {
    data: {
      base_version_id: baseVersion,
      operations: combined,
      expected_lock_version: afterPreviews.lock_version
    },
    headers: { 'Idempotency-Key': key('version') }
  })
  const versionBody = await versionResponse.json()
  assert(
    versionResponse.status() === 201,
    `保存派生版本失败: ${versionResponse.status()} ${JSON.stringify(versionBody)}`
  )
  const derived = versionBody.data.version
  assert(derived.version_no === 2, `派生版本号应为 2，实际 ${derived.version_no}`)
  assert(derived.content_sha256 && derived.content_sha256.length === 64, '派生版本缺少内容哈希')
  assert(
    versionBody.data.current_asset_version_id === derived.version_id,
    '保存后 current 版本未指向派生版本'
  )
  pass(
    2,
    '裁剪/90°旋转/矩形遮罩/多边形遮罩/透视预览 + 保存派生版本',
    `version=${derived.version_no} sha=${derived.content_sha256.slice(0, 12)}`
  )

  // ---------------------------------------------------------------- 3
  currentStep = '3 版本历史与 undo/redo'
  const versionsResponse = await reviewer.get(`/api/v1/tasks/${taskA.task_id}/versions`)
  const versions = (await versionsResponse.json()).data.items
  assert(versions.length === 2, `版本数量应为 2，实际 ${versions.length}`)
  const [original, edit] = versions
  assert(original.parent_version_id === null, '根版本不应有 parent')
  assert(edit.parent_version_id === original.version_id, '派生版本 parent 指向错误')
  assert(original.asset && original.asset.asset_id, '根版本原图资产丢失')
  assert(original.derived_asset_id === null, '根版本不应被派生资产覆盖')
  assert(edit.content_sha256 !== original.content_sha256, '派生版本与根版本内容哈希相同')

  let lockDetail = await taskDetail(reviewer, taskA.task_id)
  const undoResponse = await reviewer.post(`/api/v1/tasks/${taskA.task_id}/undo`, {
    data: { target_version_id: original.version_id, expected_lock_version: lockDetail.lock_version },
    headers: { 'Idempotency-Key': key('undo') }
  })
  assert(undoResponse.ok(), `undo 失败: ${undoResponse.status()}`)
  lockDetail = await taskDetail(reviewer, taskA.task_id)
  assert(
    lockDetail.current_asset_version_id === original.version_id,
    'undo 后 current 版本未回到根版本'
  )
  const redoResponse = await reviewer.post(`/api/v1/tasks/${taskA.task_id}/redo`, {
    data: { target_version_id: edit.version_id, expected_lock_version: lockDetail.lock_version },
    headers: { 'Idempotency-Key': key('redo') }
  })
  assert(redoResponse.ok(), `redo 失败: ${redoResponse.status()}`)
  lockDetail = await taskDetail(reviewer, taskA.task_id)
  assert(
    lockDetail.current_asset_version_id === edit.version_id,
    'redo 后 current 版本未回到派生版本'
  )
  pass(3, '非破坏式版本历史 + undo/redo', `v1 原图保留，v2 parent=v1，undo/redo 均生效`)

  // ---------------------------------------------------------------- 4
  currentStep = '4 基于派生版本 reidentify'
  const oldAttempt = lockDetail.current_attempt_id
  const reidentifyResponse = await reviewer.post(`/api/v1/tasks/${taskA.task_id}/reidentify`, {
    data: {
      asset_version_id: edit.version_id,
      parent_attempt_id: oldAttempt,
      expected_lock_version: lockDetail.lock_version
    },
    headers: { 'Idempotency-Key': key('reidentify') }
  })
  const reidentifyBody = await reidentifyResponse.json()
  assert(
    reidentifyResponse.status() === 202,
    `reidentify 失败: ${reidentifyResponse.status()} ${JSON.stringify(reidentifyBody)}`
  )
  assert(
    reidentifyBody.data.attempt.parent_attempt_id === oldAttempt,
    'reidentify 的 parent_attempt_id 不正确'
  )
  task = await taskDetail(reviewer, taskA.task_id)
  assert(task.current_attempt.sequence_no === 2, '新 attempt 序号应为 2')
  assert(task.current_attempt.trigger_type === 'explicit_reidentify', '新 attempt 触发类型错误')
  assert(task.current_attempt.input_asset_version_id === edit.version_id, '新 attempt 输入版本错误')
  assert(task.status === 'REVIEWING', `reidentify 后状态应为 REVIEWING，实际 ${task.status}`)
  assert(task.candidates.length > 0, 'reidentify 后没有候选')

  // 工作台页面可显示新候选
  browser = await chromium.launch({ channel: 'msedge', headless: true })
  const reviewerPage = await browser.newPage()
  await reviewerPage.goto(`${baseUrl}/login`)
  await reviewerPage.fill('#username', contextData.accounts.reviewer.username)
  await reviewerPage.fill('#password', contextData.accounts.reviewer.password)
  await reviewerPage.click('button[type=submit]')
  await reviewerPage.waitForURL('**/dashboard')
  await reviewerPage.goto(`${baseUrl}/review/${taskA.task_id}`)
  await reviewerPage.waitForLoadState('networkidle')
  const workspaceText = await reviewerPage.locator('body').innerText()
  assert(/候选|原图|复核/.test(workspaceText), '工作台未渲染候选/复核区域')
  const topCandidateText = task.candidates[0].pattern_code || task.candidates[0].pattern_name
  assert(topCandidateText && workspaceText.includes(topCandidateText), '工作台未显示新候选图案')
  pass(4, '派生版本 reidentify → 新 attempt → 工作台显示新候选', `attempt seq=${task.current_attempt.sequence_no}`)

  // ---------------------------------------------------------------- 5
  currentStep = '5 人工确认 confirmed'
  const confirmedTop = task.candidates[0].pattern_id
  const confirmResponse = await reviewer.post(`/api/v1/tasks/${taskA.task_id}/confirm`, {
    data: {
      outcome: 'confirmed',
      pattern_id: confirmedTop,
      reason: 'E2E confirmed',
      expected_lock_version: task.lock_version,
      asset_version_id: task.current_asset_version_id,
      parent_attempt_id: task.current_attempt_id,
      add_to_sample: true
    },
    headers: { 'Idempotency-Key': key('confirm') }
  })
  const confirmBody = await confirmResponse.json()
  assert(confirmResponse.ok(), `confirmed 失败: ${confirmResponse.status()} ${JSON.stringify(confirmBody)}`)
  const confirmed = confirmBody.data
  assert(confirmed.status === 'COMPLETED', `确认后状态应为 COMPLETED，实际 ${confirmed.status}`)
  assert(confirmed.final_pattern_id === confirmedTop, 'final_pattern_id 与所选候选不一致')
  assert(confirmed.final_outcome === 'confirmed', 'final_outcome 应为 confirmed')
  assert(confirmed.sample_id, 'add_to_sample 未产生 Sample')
  assert(confirmed.training_eligible === false, '缺少治理字段时样本不应训练合格')
  assert(
    confirmed.ineligible_reason === 'ISOLATION_FIELDS_REQUIRED',
    `样本不合格原因应为 ISOLATION_FIELDS_REQUIRED，实际 ${confirmed.ineligible_reason}`
  )
  const sampleId = confirmed.sample_id
  pass(5, 'confirmed 完成并回流样本（未达治理条件）', `sample=${sampleId} ineligible=ISOLATION_FIELDS_REQUIRED`)

  currentStep = '5b 人工确认 unable_to_determine'
  const taskB = await createTask(user, images[1] || images[0])
  await assign(admin, taskB.task_id, contextData.reviewer_id)
  let detailB = await taskDetail(reviewer, taskB.task_id)
  const earlyConfirm = await reviewer.post(`/api/v1/tasks/${taskB.task_id}/confirm`, {
    data: {
      outcome: 'unable_to_determine',
      reason: 'E2E 未开始复核',
      expected_lock_version: detailB.lock_version,
      asset_version_id: detailB.current_asset_version_id,
      parent_attempt_id: detailB.current_attempt_id,
      add_to_sample: false
    },
    headers: { 'Idempotency-Key': key('confirm-early') }
  })
  assert(
    earlyConfirm.status() === 409,
    `未开始复核时不应允许确认，实际 ${earlyConfirm.status()}`
  )

  await start(reviewer, taskB.task_id)
  detailB = await taskDetail(reviewer, taskB.task_id)
  const unableResponse = await reviewer.post(`/api/v1/tasks/${taskB.task_id}/confirm`, {
    data: {
      outcome: 'unable_to_determine',
      reason: 'E2E 图像不完整，无法判定',
      expected_lock_version: detailB.lock_version,
      asset_version_id: detailB.current_asset_version_id,
      parent_attempt_id: detailB.current_attempt_id,
      add_to_sample: false
    },
    headers: { 'Idempotency-Key': key('confirm-unable') }
  })
  const unableBody = await unableResponse.json()
  assert(unableResponse.ok(), `unable_to_determine 失败: ${unableResponse.status()} ${JSON.stringify(unableBody)}`)
  assert(unableBody.data.status === 'COMPLETED', 'unable 后状态应为 COMPLETED')
  assert(unableBody.data.final_pattern_id === null, 'unable 不应写入最终图案')
  assert(unableBody.data.final_outcome === 'unable_to_determine', 'final_outcome 应保持 unable')
  pass(5, 'unable_to_determine 完成且不得自动确认', `task=${taskB.task_id}`)

  // ---------------------------------------------------------------- 6
  currentStep = '6 审核后样本回流'
  const sampleResponse = await admin.get(`/api/v1/samples/${sampleId}`)
  const sampleBody = await sampleResponse.json()
  assert(sampleResponse.ok(), `读取回流样本失败: ${sampleResponse.status()}`)
  const sample = sampleBody.data
  assert(sample.id === sampleId, '回流样本 id 不匹配')
  assert(sample.training_eligible === false, '回流样本不应在缺少治理字段时训练合格')
  assert(
    sample.ineligible_reason === 'ISOLATION_FIELDS_REQUIRED',
    `样本 ineligible_reason 异常: ${sample.ineligible_reason}`
  )
  assert(!sample.physical_tile_id, '缺少治理字段时 physical_tile_id 应为空')
  const sampleListResponse = await admin.get('/api/v1/samples?training_eligible=false&page_size=100')
  const sampleList = (await sampleListResponse.json()).data.items
  assert(sampleList.some(item => item.id === sampleId), '样本列表未包含回流样本')
  pass(6, '回流样本落库并记录不合格原因', `physical/split 缺失 → ISOLATION_FIELDS_REQUIRED`)

  // ---------------------------------------------------------------- 7
  currentStep = '7 导出 JSON/CSV/ZIP'
  const formats = ['json', 'csv', 'zip']
  const exported = []
  for (const format of formats) {
    const createResponse = await user.post('/api/v1/exports', {
      data: {
        format,
        scope: { task_ids: [taskA.task_id] },
        include: {
          original_assets: true,
          derived_assets: true,
          attempts: true,
          review_actions: true
        }
      },
      headers: { 'Idempotency-Key': key(`export-${format}`) }
    })
    const createBody = await createResponse.json()
    assert(
      createResponse.ok() || createResponse.status() === 201,
      `创建 ${format} 导出失败: ${createResponse.status()} ${JSON.stringify(createBody)}`
    )
    const exportId = createBody.data.export_id || createBody.data.id
    assert(exportId, `${format} 导出缺少 export_id`)
    const contentResponse = await user.get(`/api/v1/exports/${exportId}/content`)
    assert(contentResponse.ok(), `${format} 下载失败: ${contentResponse.status()}`)
    const headers = contentResponse.headers()
    const expectedType = {
      json: 'application/json',
      csv: 'text/csv',
      zip: 'application/zip'
    }[format]
    assert(
      (headers['content-type'] || '').includes(expectedType),
      `${format} Content-Type 异常: ${headers['content-type']}`
    )
    const disposition = headers['content-disposition'] || ''
    assert(
      disposition.includes(`minnan-export-${exportId}.${format}`),
      `${format} Content-Disposition 缺少文件名: ${disposition}`
    )
    const signature = headers['x-content-sha256'] || ''
    assert(/^[0-9a-f]{64}$/.test(signature), `${format} X-Content-SHA256 异常: ${signature}`)
    const buffer = await contentResponse.body()
    assert(buffer.length > 0, `${format} 导出内容为空`)
    const target = path.join(exportsDir, `export.${format}`)
    fs.writeFileSync(target, buffer)
    exported.push({ format, exportId, bytes: buffer.length, signature })
  }
  pass(7, 'JSON/CSV/ZIP 导出下载与响应头校验', exported.map(item => `${item.format}:${item.bytes}B`).join(' '))

  // ---------------------------------------------------------------- 8
  currentStep = '8 权限隔离'
  const taskC = await createTask(user, images[2] || images[0])
  const unassignedDetail = await reviewer.get(`/api/v1/tasks/${taskC.task_id}`)
  assert(unassignedDetail.status() === 404, `reviewer 读取未分派任务应 404，实际 ${unassignedDetail.status()}`)
  const unassignedStart = await reviewer.post(`/api/v1/tasks/${taskC.task_id}/start`, {
    data: { expected_lock_version: 2 },
    headers: { 'Idempotency-Key': key('start-unassigned') }
  })
  assert(unassignedStart.status() === 404, `reviewer 处理未分派任务应 404，实际 ${unassignedStart.status()}`)
  const userQueue = await user.get('/api/v1/review-queue')
  assert(userQueue.status() === 403, `user 访问复核队列应 403，实际 ${userQueue.status()}`)
  const userConfirm = await user.post(`/api/v1/tasks/${taskA.task_id}/confirm`, {
    data: {
      outcome: 'confirmed',
      pattern_id: confirmedTop,
      expected_lock_version: 1,
      asset_version_id: baseVersion,
      parent_attempt_id: baseAttempt,
      add_to_sample: false
    },
    headers: { 'Idempotency-Key': key('user-confirm') }
  })
  assert(userConfirm.status() === 403, `user 执行确认应 403，实际 ${userConfirm.status()}`)
  pass(8, '普通用户/复核员权限隔离', '未分派任务 404、user 队列 403、user 确认 403')

  console.log(JSON.stringify({ passed: results.length, total: 8, results }))
  process.exitCode = 0
} catch (error) {
  console.error(`E2E FAILED at [${currentStep}]: ${error.message}`)
  if (browser) {
    try {
      const pages = browser.contexts().flatMap(ctx => ctx.pages())
      if (pages[0]) {
        await pages[0].screenshot({ path: path.join(shotsDir, 'advanced-failure.png'), fullPage: true })
      }
    } catch {
      /* 截图失败不掩盖原始错误 */
    }
  }
  console.log(JSON.stringify({ passed: results.length, total: 8, results, failedAt: currentStep, error: error.message }))
  process.exitCode = 1
} finally {
  if (browser) await browser.close()
}