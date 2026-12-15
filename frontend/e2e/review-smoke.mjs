/**
 * 闽南花砖系统最小 E2E：登录、普通用户上传、任务详情、复核员队列与工作台。
 *
 * 使用系统 Edge（channel: msedge，headless）与 playwright-core；
 * 服务进程与临时数据库由 scripts/test-e2e.ps1 准备，不依赖现有 8000 服务。
 *
 * 用法：node frontend/e2e/review-smoke.mjs <root> <baseUrl>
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
const context = JSON.parse(fs.readFileSync(path.join(root, 'e2e-context.json'), 'utf8'))
const shots = path.join(root, 'shots')
fs.mkdirSync(shots, { recursive: true })

const results = []
const record = (name, detail) => {
  results.push({ name, status: 'passed', detail })
  console.log(`PASS ${name}${detail ? `: ${detail}` : ''}`)
}

async function login(page, account) {
  await page.goto(`${baseUrl}/login`)
  await page.fill('#username', account.username)
  await page.fill('#password', account.password)
  await page.click('button[type=submit]')
  await page.waitForURL('**/dashboard', { timeout: 20000 })
}

let browser
try {
  browser = await chromium.launch({ channel: 'msedge', headless: true })

  // 1) 普通用户登录并上传合成图片
  const userContext = await browser.newContext()
  const userPage = await userContext.newPage()
  await login(userPage, context.accounts.user)
  record('普通用户登录', context.accounts.user.username)

  await userPage.goto(`${baseUrl}/tasks`)
  await userPage.getByRole('button', { name: '新建任务' }).click()
  await userPage.setInputFiles('input[type=file]', context.image_path)
  await userPage.getByRole('button', { name: /创建识别任务/ }).click()
  await userPage.getByText('任务 ID').first().waitFor({ timeout: 60000 })
  record('普通用户上传', path.basename(context.image_path))

  // 2) 通过用户 API 取到刚创建的任务
  const userApi = await request.newContext({ baseURL: baseUrl })
  const userLogin = await userApi.post('/api/v1/auth/login', {
    data: { username: context.accounts.user.username, password: context.accounts.user.password }
  })
  if (!userLogin.ok()) throw new Error(`用户 API 登录失败: ${userLogin.status()}`)
  const listResponse = await userApi.get('/api/v1/tasks?page=1&page_size=10')
  const list = (await listResponse.json()).data
  const task = list.items.find(item => item.status === 'REVIEW_QUEUED')
  if (!task) throw new Error('未找到待复核任务，上传或识别可能失败')
  const taskId = task.task_id

  // 3) 任务详情页
  await userPage.goto(`${baseUrl}/tasks/${taskId}`)
  await userPage.waitForLoadState('networkidle')
  const detailText = await userPage.locator('body').innerText()
  if (!/REVIEW_QUEUED|待复核|复核队列/.test(detailText)) {
    throw new Error('任务详情未显示待复核状态')
  }
  record('任务详情', taskId)

  // 4) 管理员通过 API 分派给复核员
  const adminApi = await request.newContext({ baseURL: baseUrl })
  const adminLogin = await adminApi.post('/api/v1/auth/login', {
    data: { username: context.accounts.manager.username, password: context.accounts.manager.password }
  })
  if (!adminLogin.ok()) throw new Error(`管理员 API 登录失败: ${adminLogin.status()}`)
  const detailResponse = await adminApi.get(`/api/v1/tasks/${taskId}`)
  const detail = (await detailResponse.json()).data
  const assign = await adminApi.post(`/api/v1/tasks/${taskId}/assign`, {
    data: { reviewer_id: context.reviewer_id, expected_lock_version: detail.lock_version },
    headers: { 'Idempotency-Key': `e2e-assign-${Date.now()}` }
  })
  if (!assign.ok()) throw new Error(`分派失败: ${assign.status()} ${await assign.text()}`)
  record('管理员分派', 'reviewer=check1')

  // 5) 复核员队列与工作台
  const reviewerContext = await browser.newContext()
  const reviewerPage = await reviewerContext.newPage()
  await login(reviewerPage, context.accounts.reviewer)
  await reviewerPage.goto(`${baseUrl}/review`)
  await reviewerPage.waitForLoadState('networkidle')
  const queueText = await reviewerPage.locator('body').innerText()
  if (!queueText.includes(taskId)) {
    await reviewerPage.screenshot({ path: path.join(shots, 'queue-missing.png'), fullPage: true })
    throw new Error('复核队列未显示已分派任务')
  }
  record('复核队列', taskId)

  await reviewerPage.getByRole('button', { name: '开始', exact: true }).first().click()
  await reviewerPage.waitForURL(`**/review/${taskId}`, { timeout: 20000 })
  await reviewerPage.waitForLoadState('networkidle')
  const workspaceText = await reviewerPage.locator('body').innerText()
  if (!/复核|候选|原图/.test(workspaceText)) {
    await reviewerPage.screenshot({ path: path.join(shots, 'workspace.png'), fullPage: true })
    throw new Error('复核工作台未加载')
  }
  record('复核工作台', taskId)

  console.log(JSON.stringify({ passed: results.length, results }))
  process.exitCode = 0
} catch (error) {
  console.error(`E2E FAILED: ${error.message}`)
  if (browser) {
    try {
      const pages = browser.contexts().flatMap(ctx => ctx.pages())
      if (pages[0]) await pages[0].screenshot({ path: path.join(shots, 'failure.png'), fullPage: true })
    } catch {
      /* 截图失败不掩盖原始错误 */
    }
  }
  console.log(JSON.stringify({ passed: results.length, results, error: error.message }))
  process.exitCode = 1
} finally {
  if (browser) await browser.close()
}