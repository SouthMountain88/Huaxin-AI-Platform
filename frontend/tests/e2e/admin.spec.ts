import { test, expect } from '@playwright/test'
test('管理员七个模块和模拟环境', async ({ page }) => {
  test.setTimeout(240000)
  page.setDefaultTimeout(15000)
  const errors: string[] = []
  let polls = 0,
    probes = 0
  page.on('pageerror', (e) => errors.push(e.message))
  page.on('request', (req) => {
    if (req.url().endsWith('/admin/dashboard')) polls++
    if (req.url().endsWith('/probe')) probes++
  })
  page.on('response', (r) => {
    if (r.status() >= 400 && r.status() !== 401) console.log('response', r.status(), r.url().split('?')[0])
  })
  await page.goto('/login')
  await page.locator('#username').fill('demo300')
  await page.locator('#password').fill(process.env.HX_BROWSER_INITIAL!)
  await page.getByRole('button', { name: '登录', exact: true }).click()
  await expect(page.getByText('GPU 0', { exact: true })).toBeVisible()
  await expect(page.locator('.device details')).toHaveCount(4)
  await expect(page.locator('canvas')).toHaveCount(4)
  await expect(page.locator('.host')).toContainText('CPU')
  await expect(page.locator('.host')).toContainText('内存')
  await expect(page.locator('.host')).toContainText('mock:/data')
  await expect(page.locator('.kpis')).toContainText('128 GiB')
  await expect.poll(() => polls).toBeGreaterThan(1)
  await page.getByRole('button', { name: '7 天' }).click()
  await expect(page.getByRole('button', { name: '7 天' })).toHaveClass(/chosen/)
  await page.getByRole('button', { name: '24 小时' }).click()
  const modules = [
    'dashboard',
    'models',
    'users',
    'api-keys',
    'usage',
    'requests',
    'settings',
    'audit-logs',
  ]
  for (const [width, height] of [
    [1440, 900],
    [1920, 1080],
    [1024, 768],
  ]) {
    await page.setViewportSize({ width, height })
    for (const k of modules) {
      await page.goto('/admin/' + k)
      await page.locator('h1').first().waitFor()
      if (k === 'dashboard') await expect(page.locator('canvas')).toHaveCount(4)
      if (k === 'models') await expect(page.locator('.model-card')).toHaveCount(3)
      if (k === 'usage') await expect(page.locator('canvas')).toHaveCount(8)
      if (['users', 'api-keys', 'requests', 'audit-logs'].includes(k))
        await expect(page.locator('tr.el-table__row').first()).toBeVisible()
      if (k === 'settings') await expect(page.locator('#default_rpm')).toBeVisible()
      await page.waitForTimeout(450)
      expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(width + 2)
      await page.evaluate(() => {
        const el = document.createElement('div')
        el.textContent = 'Mock · 模拟数据 / 浏览器验收'
        el.style.cssText =
          'position:fixed;bottom:4px;right:6px;z-index:9999;font:12px Microsoft YaHei;color:#526782;background:white;padding:4px 8px'
        document.body.append(el)
      })
      await page.screenshot({
        path: '../evidence/phase6b/regression/flows/admin/' + width + '-' + k + '.png',
        fullPage: true,
        animations: 'disabled',
      })
    }
  }
  await page.setViewportSize({ width: 1440, height: 900 })
  await page.goto('/admin/dashboard')
  await expect(page.locator('.device details')).toHaveCount(4)
  await page.getByRole('link', { name: '模型管理' }).click()
  const old = polls
  await page.waitForTimeout(5400)
  expect(polls).toBe(old)
  expect(probes).toBe(0)
  await page.getByRole('button', { name: '联通测试' }).first().click()
  await page.getByRole('button', { name: '开始测试' }).click()
  await expect(page.getByText(/联通成功/).first()).toBeVisible()
  expect(probes).toBe(1)
  await page.getByText('详情与配置').first().click()
  await expect(page.getByText('模型详情', { exact: true })).toBeVisible()
  await page.keyboard.press('Escape')
  await page.getByRole('link', { name: '用户管理' }).click()
  await page.getByText('导入 CSV').click()
  await page
    .locator('input[type=file]')
    .setInputFiles({
      name: 'test.csv',
      mimeType: 'text/csv',
      buffer: Buffer.from('username,display_name\nabc,张三\nABC,张四'),
    })
  await page.getByText('预检', { exact: true }).click()
  await expect(page.getByText(/第 2 行重复/)).toBeVisible()
  await page.keyboard.press('Escape')
  await page.getByRole('link', { name: '调用日志' }).click()
  await page.locator('button.btn-next').click()
  await expect(page.locator('.el-pager li.is-active')).toHaveText('2')
  await page.getByText('详情', { exact: true }).first().click()
  await expect(page.getByText('最终状态', { exact: true })).toBeVisible()
  await page.keyboard.press('Escape')
  await page.getByRole('link', { name: '用量统计' }).click()
  await page.getByRole('button', { name: '今日' }).click()
  const download = page.waitForEvent('download')
  await page.getByText('导出查询结果').click()
  expect((await download).suggestedFilename()).toContain('.csv')
  await page.route('**/api/v1/admin/models', async (route) => {
    const body = await (await route.fetch()).json()
    body.items[0].health.status = 'timeout'
    body.items[1].health.status = 'healthy'
    await route.fulfill({json: body})
  })
  await page.goto('/admin/models')
  await expect(page.locator('.model-card').nth(0)).toContainText('超时')
  await expect(page.locator('.model-card').nth(1)).toContainText('正常')
  expect(probes).toBe(1)
  expect(errors).toEqual([])
})
