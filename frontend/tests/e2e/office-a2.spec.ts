import { expect, test, type Locator, type Page } from '@playwright/test'
import { execFileSync } from 'node:child_process'
import { createHash, randomUUID } from 'node:crypto'
import { readFile } from 'node:fs/promises'

const instruction = '根据这份天车文档，制作一份4页的ppt供新人培训展示学习。'
const name = '合成天车培训.pdf'
const python = process.platform === 'win32' ? '../backend/.venv/Scripts/python.exe' : '../backend/.venv/bin/python'

function material(pages: number) {
  return execFileSync(python, ['-c', `import io, sys
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.cidfonts import UnicodeCIDFont
from reportlab.pdfgen.canvas import Canvas
pdfmetrics.registerFont(UnicodeCIDFont("STSong-Light"))
buf = io.BytesIO()
pdf = Canvas(buf, invariant=1)
for n in range(int(sys.argv[1])):
    pdf.setFont("STSong-Light", 12)
    pdf.drawString(30, 800, f"天车培训合成材料 · 第{n+1}页")
    for i in range(20):
        pdf.drawString(30, 770-22*i, f"工位{n+1} 检查项{i+1}  检查设备及防护用品，隔离电源，复核状态，登记结果并签到。")
    pdf.showPage()
pdf.save()
sys.stdout.buffer.write(buf.getvalue())`, String(pages)])
}

test.beforeEach(async ({ page }) => {
  page.setDefaultTimeout(25000)
  await page.goto('/login')
  await page.locator('#username').fill('office_' + process.env.HX_BROWSER_SUFFIX)
  await page.locator('#password').fill(process.env.HX_BROWSER_INITIAL!)
  await page.getByRole('button', { name: '登录', exact: true }).click()
  await expect(page.locator('.dock small')).toContainText('Mock')
})

async function send(page: Page, pages: number) {
  await page.locator('input[type=file]').setInputFiles({ name, mimeType: 'application/pdf', buffer: material(pages) })
  await page.locator('textarea').fill(instruction)
  await page.getByRole('button', { name: '发送', exact: true }).click()
  await expect(page.locator('.office-source a').first()).toHaveText(name, { timeout: 35000 })
}

async function checkDownload(page: Page, card: Locator) {
  await expect(card.locator('.status')).toContainText('已完成', { timeout: 65000 })
  await expect(card.locator('.status')).toHaveAttribute('aria-expanded', 'false')
  await expect(card.locator('.office-spinner')).toHaveCount(0)
  const link = card.locator('.asset a')
  const event = page.waitForEvent('download')
  await link.click()
  const file = await event
  try {
    expect(await file.failure()).toBeNull()
    expect(file.suggestedFilename()).toMatch(/\.pptx$/i)
    const path = await file.path()
    const content = execFileSync(python, ['-c', `import sys
from pptx import Presentation
slides = Presentation(sys.argv[1]).slides
assert len(slides) == 4
for s in slides:
    assert any(x.has_text_frame and x.text.strip() for x in s.shapes)
print(len(slides))`, path], { encoding: 'utf8' })
    expect(content.trim()).toBe('4')
    console.log('PPTX', content.trim(), createHash('sha256').update(await readFile(path)).digest('hex'))
  } finally {
    await file.delete()
  }
}

test('长 PDF 生成总计四页，进度、持续动画、刷新和下载', async ({ page }) => {
  test.setTimeout(145000)
  await page.emulateMedia({ reducedMotion: 'no-preference' })
  await send(page, 10)
  const card = page.locator('.output')
  const spinner = card.locator('.status .office-spinner')
  await expect(spinner).toHaveCSS('animation-iteration-count', 'infinite')
  await expect(spinner).toHaveCSS('animation-play-state', 'running')
  const initial = await spinner.evaluate(el => getComputedStyle(el).transform)
  await expect.poll(() => spinner.evaluate(el => getComputedStyle(el).transform)).not.toBe(initial)
  await page.emulateMedia({ reducedMotion: 'reduce' })
  await expect(spinner).toHaveCSS('animation-name', 'none')
  await page.emulateMedia({ reducedMotion: 'no-preference' })
  await expect(spinner).toHaveCSS('animation-iteration-count', 'infinite')
  await expect(card.locator('header')).toContainText(/处理长材料|合并分段|生成并检查幻灯片/, { timeout: 45000 })
  await page.reload()
  await expect(page.locator('.question')).toContainText(instruction)
  await checkDownload(page, card)
  await card.locator('.status').click()
  await expect(card.locator('.steps')).toContainText('处理长材料 · 第 1/')
  await expect(card.locator('.steps')).toContainText('合并分段并规划幻灯片')
  await expect(card.locator('.steps')).toContainText('生成并检查幻灯片')
})

test('回放规划失败后手动重新生成，保留原件和原始指令，单次提交', async ({ page }) => {
  test.setTimeout(145000)
  const calls: {inputs:string[], text:string, submission_id:string, conversation_id:string}[] = []
  let originals = 0
  page.on('request', req => {
    const path = new URL(req.url()).pathname
    if (req.method() !== 'POST') return
    if (path.endsWith('/office/requests')) calls.push(req.postDataJSON())
    if (path.endsWith('/office/originals')) originals++
  })
  // Only the failed response is simulated. The original is saved by the API and the retry runs real tools.
  await page.route('**/office/requests', route => {
    const req = route.request().postDataJSON()
    return route.fulfill({ json: {
      id: randomUUID(), conversation_id: req.conversation_id, submission_id: req.submission_id,
      created_at: new Date().toISOString(), tool: 'office.compose', instruction: req.text,
      status: 'failed', error: 'invalid_slide_plan', progress: 30, files: [], request_ids: [],
      timeline: ['读取附件', '规划幻灯片内容'],
      plan: { intent: 'rebuild', formats: ['pptx'], steps: ['source.read', 'report.build', 'slides.write'],
        inputs: [{ id: req.inputs[0], name, kind: 'original', version: 1 }] },
    } })
  }, { times: 1 })
  await send(page, 1)
  const first = page.locator('.output').first()
  await expect(first.locator('.status.failed')).toContainText('规划幻灯片内容')
  await expect(first.locator('.failure')).toContainText('幻灯片规划')
  await expect(first.locator('.asset a,.office-spinner')).toHaveCount(0)
  expect(calls).toHaveLength(1)
  expect(calls[0].inputs).toHaveLength(1)
  expect(calls[0].text).toBe(instruction)
  await first.getByRole('button', { name: '重新生成', exact: true }).click()
  await expect(page.locator('.output')).toHaveCount(2)
  await checkDownload(page, page.locator('.output').last())
  expect(calls).toHaveLength(2)
  expect(calls[1].inputs).toEqual(calls[0].inputs)
  expect(calls[1].conversation_id).toBe(calls[0].conversation_id)
  expect(calls[1].text).toBe(instruction)
  expect(calls[1].submission_id).not.toBe(calls[0].submission_id)
  expect(originals).toBe(1)
})

test('文件检查失败单独提示，取消真实任务后动画停止', async ({ page }) => {
  test.setTimeout(85000)
  await page.route('**/office/requests', route => route.fulfill({ json: {
    id: randomUUID(), tool: 'office.compose', status: 'failed', error: 'quality_failed',
    instruction: '生成新人培训PPT', timeline: ['规划幻灯片内容', '生成并检查幻灯片'],
    plan: { intent: 'generate', inputs: [], formats: ['pptx'] }, files: [], request_ids: [],
    created_at: new Date().toISOString(),
  } }), { times: 1 })
  await page.locator('textarea').fill('生成新人培训PPT')
  await page.getByRole('button', { name: '发送', exact: true }).click()
  await expect(page.locator('.status.failed')).toContainText('生成并检查幻灯片')
  await expect(page.locator('.failure')).toContainText('文件未通过完整性检查')
  await expect(page.locator('.output .asset a,.office-spinner')).toHaveCount(0)
  await page.getByRole('button', { name: '新建对话' }).click()
  await send(page, 10)
  const card = page.locator('.output')
  await expect(card.locator('.office-spinner')).toBeVisible()
  await card.getByText('取消任务', { exact: true }).click()
  await expect(card).toContainText('已取消')
  await expect(card.locator('.office-spinner,.asset a')).toHaveCount(0)
  await page.reload()
  await expect(card).toContainText('已取消')
  await expect(card.locator('.office-spinner,.asset a')).toHaveCount(0)
})
