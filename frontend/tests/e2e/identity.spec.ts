import { test, expect, type Page } from '@playwright/test'
import { randomBytes } from 'node:crypto'
const initial = process.env.HX_BROWSER_INITIAL!
const suffix = process.env.HX_BROWSER_SUFFIX!
const admin = 'admin_' + suffix
const employee = 'emp_' + suffix
const fresh = () => randomBytes(24).toString('hex')

async function login(page: Page, name: string, password: string) {
  await page.goto('/login')
  await page.locator('#username').fill(name)
  await page.locator('#password').fill(password)
  await page.getByRole('button', { name: '登录', exact: true }).click()
}
async function logout(page: Page) {
  await page.getByRole('button', { name: '账号菜单' }).click()
  await page.getByRole('menuitem', { name: '退出登录' }).click()
  await expect(page).toHaveURL(/\/login$/)
}
async function change(page: Page, old: string, next: string) {
  await expect(page).toHaveURL(/\/change-password$/)
  await page.locator('#old').fill(old)
  await page.locator('#new').fill(next)
  await page.locator('#repeat').fill(next)
  await page.getByRole('button', { name: '确认修改' }).click()
  await expect(page).toHaveURL(/\/login$/)
}
function field(page: Page, testId: string) {
  return page.locator('input[data-testid="' + testId + '"], [data-testid="' + testId + '"] input')
}
test('登录、首次改密、用户管理、权限隔离与审计', async ({ page }) => {
  const errors: string[] = []
  page.on('pageerror', (e) => errors.push(e.name))
  const next = fresh(),
    temporary = fresh(),
    staffPassword = fresh()
  await page.goto('/login')
  await expect(page.locator('#username')).toBeVisible()
  await page.screenshot({ path: '../.local/login.png' })
  await login(page, admin, initial)
  await change(page, initial, next)
  await login(page, admin, next)
  await expect(page).toHaveURL(/\/admin\/dashboard$/)
  await expect(page.locator('canvas')).toHaveCount(4)
  await expect(page.getByText('测试管理员').first()).toBeVisible()
  await page.screenshot({ path: '../.local/dashboard.png', animations: 'disabled' })
  await page.getByRole('link', { name: '角色与权限' }).click()
  await expect(page.getByText('角色权限矩阵')).toBeVisible()
  await page.getByRole('link', { name: '用户管理' }).click()
  await page.getByTestId('users-create').click()
  await field(page, 'user-username').fill(employee)
  await field(page, 'user-display-name').fill('验收员工')
  await field(page, 'user-temporary-password').fill(temporary)
  await page.getByTestId('user-models').getByText('Qwen3.8-27B-FP8').click()
  await page.getByTestId('user-save').click()
  const row = page.getByRole('row').filter({ hasText: employee }).first()
  await expect(row).toContainText('验收员工')
  await row.getByTestId('user-edit').click()
  await field(page, 'user-display-name').fill('验收人员')
  await page.getByTestId('user-save').click()
  await expect(row).toContainText('验收人员')
  await expect(page.locator('.el-drawer:visible, .el-message:visible')).toHaveCount(0)
  await page.screenshot({ path: '../.local/users.png' })
  await row.getByTestId('user-detail').click()
  await expect(page.getByText('用户详情', { exact: true })).toBeVisible()
  await page.keyboard.press('Escape')
  await row.getByTestId('user-toggle').click()
  await page.getByRole('button', { name: '确认禁用' }).click()
  await expect(row.getByTestId('user-toggle')).toHaveText('启用')
  await logout(page)
  await login(page, employee, temporary)
  await expect(page.locator('.err')).toHaveText('账号或密码无效')
  await login(page, admin, next)
  await page.getByRole('link', { name: '用户管理' }).click()
  await row.getByTestId('user-toggle').click()
  await page.getByRole('button', { name: '确认启用' }).click()
  await expect(row.getByTestId('user-toggle')).toHaveText('禁用')
  await page.getByRole('link', { name: '系统设置' }).click()
  await expect(page.locator('.content input').first()).toBeVisible()
  await page.locator('#default_key_ttl_days').fill('150')
  await page.getByRole('button', { name: '保存更改' }).click()
  await page.getByRole('button', { name: '确认保存' }).click()
  await expect(page.getByText('系统设置已保存')).toBeVisible()
  await page.getByRole('link', { name: '操作审计' }).click()
  await expect(page.getByRole('row').filter({ hasText: '修改系统设置' }).first()).toBeVisible()
  await expect(page.getByRole('row').filter({ hasText: '启用用户' }).first()).toBeVisible()
  await logout(page)
  await login(page, employee, temporary)
  await change(page, temporary, staffPassword)
  await login(page, employee, staffPassword)
  await expect(page).toHaveURL(/\/workspace\/chat$/)
  await expect(page.getByText('千问3.8', { exact: true })).toBeVisible()
  await expect(page.getByRole('link', { name: '用户管理' })).toHaveCount(0)
  await page.getByRole('link', { name: '我的 API Key' }).click()
  await page.getByRole('button', { name: '创建 Key' }).click()
  await page.locator('#keyname').fill('个人验收')
  await page.getByText('千问3.8', { exact: true }).click()
  await page.getByRole('button', { name: '确认签发' }).click()
  await expect(page.getByText('密钥仅显示一次')).toBeVisible()
  await page.getByRole('button', { name: '我已保存' }).click()
  await page.reload()
  await expect(page.getByText('个人验收')).toBeVisible()
  await expect(page.locator('#secret')).toHaveCount(0)
  await page.getByRole('button', { name: '禁用', exact: true }).click()
  await page.getByRole('button', { name: '确认禁用' }).click()
  await expect(
    page.getByRole('row').filter({ hasText: '个人验收' }).getByText('已禁用', { exact: true }),
  ).toBeVisible()
  await page.goto('/admin/users')
  await expect(page).toHaveURL(/\/workspace\/chat$/)
  expect((await page.request.get('/api/v1/admin/users')).status()).toBe(403)
  expect(await page.evaluate(() => [localStorage.length, sessionStorage.length, document.cookie])).toEqual([
    0,
    0,
    '',
  ])
  await logout(page)
  expect(errors).toEqual([])
})
test('开发者移动端仅显示个人工作区', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 })
  await login(page, 'developer_' + suffix, initial)
  await expect(page).toHaveURL(/\/workspace\/chat$/)

  await page.getByRole('button', { name: '菜单', exact: true }).click()
  await expect(page.getByRole('link', { name: '个人设置' })).toBeVisible()
  await page.getByRole('link', { name: '个人设置' }).click()
  await expect(page.locator('.intro')).toContainText('开发者')
  await expect(page.getByRole('link', { name: '用户管理' })).toHaveCount(0)
})
