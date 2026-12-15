/**
 * 认证页 UI 冒烟检查（不创建账号、不修改数据库）：
 * 1) 登录页不出现演示账号、SYNTHETIC_ONLY、错误代码或 request_id；
 * 2) 错误凭据只显示友好提示；
 * 3) 注册页可访问，并给出可读的本地校验提示。
 *
 * 运行：node e2e/auth-ui.mjs
 * 可用 BASE_URL 覆盖默认地址，例如 BASE_URL=http://127.0.0.1:8013
 */
import { chromium } from 'playwright-core'

const baseUrl = process.env.BASE_URL ?? 'http://127.0.0.1:8000'
const failures = []
let browser

function check(condition, label) {
  if (condition) {
    console.log(`PASS  ${label}`)
  } else {
    failures.push(label)
    console.log(`FAIL  ${label}`)
  }
}

try {
  browser = await chromium.launch({ channel: 'msedge', headless: true })
  const page = await browser.newPage({ viewport: { width: 1440, height: 960 } })

  await page.goto(`${baseUrl}/login`, { waitUntil: 'networkidle' })
  const loginText = await page.locator('body').innerText()
  check(loginText.includes('登录工作区'), '登录页显示标题')
  check(!loginText.includes('演示账号'), '登录页不展示演示账号')
  check(!loginText.includes('SYNTHETIC_ONLY'), '登录页不展示 SYNTHETIC_ONLY')
  check(!loginText.includes('REFERENCE LIBRARY DEMO'), '登录页不展示 DEMO 横幅')
  check(!loginText.includes('request_id'), '登录页不展示 request_id')
  check(!loginText.includes('AUTH_INVALID_CREDENTIALS'), '登录页不展示错误代码')
  check((await page.inputValue('#username')) === '', '登录页不预填账号')
  check(await page.locator('a[href="/register"]').count() > 0, '登录页提供注册入口')

  await page.fill('#username', 'ui-check-not-a-user')
  await page.fill('#password', 'WrongPass12345')
  await page.click('button[type=submit]')
  const alert = page.locator('.auth-alert')
  await alert.waitFor({ state: 'visible', timeout: 15000 })
  const alertText = (await alert.innerText()).trim()
  check(alertText.includes('账号或密码不正确'), '错误凭据显示友好提示')
  check(!alertText.includes('AUTH_') && !alertText.includes('request_id'), '错误提示不含技术细节')

  await page.goto(`${baseUrl}/register`, { waitUntil: 'networkidle' })
  const registerText = await page.locator('body').innerText()
  check(registerText.includes('创建账号'), '注册页显示标题')
  check(await page.locator('#register-confirm-password').count() === 1, '注册页包含确认密码字段')
  check(registerText.includes('至少 12 位'), '注册页说明密码规则')

  await page.fill('#register-username', 'ui-check-user')
  await page.fill('#register-password', 'short1')
  await page.fill('#register-confirm-password', 'short1')
  await page.click('button[type=submit]')
  const registerAlert = page.locator('.auth-alert')
  await registerAlert.waitFor({ state: 'visible', timeout: 5000 })
  check((await registerAlert.innerText()).includes('密码至少需要 12 位字符'), '注册页拦截过短密码')

  await page.fill('#register-password', 'TileCheck2026!')
  await page.fill('#register-confirm-password', 'TileCheck2026?')
  const mismatch = page.locator('.auth-hint-bad')
  await mismatch.waitFor({ state: 'visible', timeout: 5000 })
  check((await mismatch.innerText()).includes('两次输入的密码不一致'), '注册页提示两次密码不一致')

  if (process.env.AUTH_UI_REGISTER === '1') {
    const username = `ui_check_${Date.now()}`
    await page.fill('#register-username', username)
    await page.fill('#register-password', 'TileCheck2026!')
    await page.fill('#register-confirm-password', 'TileCheck2026!')
    await page.click('button[type=submit]')
    await page.waitForURL('**/dashboard', { timeout: 20000 })
    check(page.url().endsWith('/dashboard'), '注册成功后自动进入工作区')
    check((await page.locator('body').innerText()).includes('总览'), '工作区已载入')

    await page.click('button[aria-label="退出登录"]')
    await page.waitForURL('**/login', { timeout: 10000 })
    check((await page.inputValue('#username')) === username, '退出后回填记住的账号')
    await page.fill('#password', 'TileCheck2026!')
    await page.click('button[type=submit]')
    await page.waitForURL('**/dashboard', { timeout: 20000 })
    check(page.url().endsWith('/dashboard'), '已注册账号可再次登录')
  }
} catch (error) {
  failures.push(error.stack ?? String(error))
  console.error(error)
} finally {
  await browser?.close()
}

if (failures.length) {
  console.log(`\nAUTH_UI_FAILED ${failures.length}`)
  process.exit(1)
}
console.log('\nAUTH_UI_PASSED')