import { test, expect } from '@playwright/test'
import { createHash } from 'node:crypto'
import { readFile } from 'node:fs/promises'

test('本人会话通过同源浏览器下载已校验办公文件，删除后链接失效', async ({ page }) => {
  await page.goto('/login')
  await page.locator('#username').fill('office_' + process.env.HX_BROWSER_SUFFIX)
  await page.locator('#password').fill(process.env.HX_BROWSER_INITIAL!)
  await page.getByRole('button', { name: '登录', exact: true }).click()
  await expect(page).toHaveURL(/\/workspace\/chat$/)
  const reply = page.waitForResponse('**/api/v1/playground/chat/completions')
  await page.locator('textarea').fill('Synthetic office download check')
  await page.locator('textarea').press('Enter')
  const r = await reply
  expect(r.status()).toBe(200)
  await expect(page.locator('.bill')).toContainText('成功 · 模拟用量')
  await expect(page.getByRole('button', { name:'停止生成' })).toHaveCount(0)
  const cid = r.headers()['x-conversation-id']
  expect(cid).toBeTruthy()
  const job = await page.evaluate(async (conversation_id) => {
    const { csrf_token } = await (await fetch('/api/v1/auth/session')).json()
    const res = await fetch('/api/v1/playground/office/jobs', {
      method: 'POST', headers: { 'X-CSRF-Token': csrf_token, 'Content-Type': 'application/json' },
      body: JSON.stringify({ conversation_id, submission_id: crypto.randomUUID(), tool: 'sample.pdf', params: { pages: 2 } }),
    })
    if (res.status !== 202) throw Error('Office submission ' + res.status)
    return (await res.json()).id
  }, cid)
  const status = () => page.evaluate(async id => (await fetch('/api/v1/playground/office/jobs/' + id)).json(), job)
  await expect.poll(async () => (await status()).status, { timeout: 30000 }).toEqual('succeeded')
  const file = (await status()).files[0]
  const path = '/api/v1/playground/office/files/' + file.id + '/download'
  const pending = page.waitForEvent('download', {timeout:15000})
  await page.evaluate(url => {
    const link = document.createElement('a')
    link.href = url
    link.click()
  }, path)
  const download = await pending
  expect(download.suggestedFilename()).toEqual('sample-v1.pdf')
  const bytes = await readFile(await download.path())
  expect(bytes.subarray(0,4).toString()).toBe('%PDF')
  expect(createHash('sha256').update(bytes).digest('hex')).toBe(file.sha256)
  await download.delete()
  await page.locator('.past.active').getByLabel('对话操作').click()
  await page.getByRole('menuitem', { name: '删除对话' }).click()
  await page.getByRole('button', { name: '确认删除', exact: true }).click()
  await expect.poll(() => page.evaluate(async url => (await fetch(url)).status, path)).toEqual(404)
})
