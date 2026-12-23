import { test, expect, type Page } from '@playwright/test'

const user = (role: string) => role + '_' + process.env.HX_BROWSER_SUFFIX
async function login(page: Page, role = 'employee') {
  await page.goto('/login')
  await page.locator('#username').fill(role === 'admin' ? 'demo300' : user(role))
  await page.locator('#password').fill(process.env.HX_BROWSER_INITIAL!)
  await page.getByRole('button', { name: '登录', exact: true }).click()
  if (role === 'admin') {
    await page.getByRole('link', { name: '员工工作台' }).click()
  }
  await expect(page).toHaveURL(/\/workspace\/chat$/)
  await expect(page.locator('textarea')).toBeEnabled()
  await expect(page.locator('aside nav a')).toHaveCount(4)
  await expect(page.locator('aside .new-chat')).toHaveCount(1)
  await expect(page.locator('.chat-shell .history,.workspace .crumb')).toHaveCount(0)
}
const button = (page: Page, name: string) => page.getByRole('button', { name, exact: true })
async function removeActive(page: Page) {
  await page.locator('.past.active').getByLabel('对话操作').click()
  await page.getByRole('menuitem',{name:'删除对话'}).click()
}
async function send(page: Page, text: string) {
  await page.locator('textarea').fill(text)
  await page.locator('textarea').press('Enter')
}
async function logout(page: Page) {
  await button(page, '账号菜单').click()
  await page.getByRole('menuitem', { name: '退出登录' }).click()
  await expect(page).toHaveURL(/\/login$/)
}
const endpoint = '**/api/v1/playground/chat/completions'
test('员工增量、思考、上下文、计量、取消回收和退出隔离', async ({ page }) => {
  await page.addInitScript(() => {
    let value = ''
    Object.defineProperty(navigator, 'clipboard', {
      value: {
        writeText: async (s: string) => {
          value = s
        },
        readText: async () => value,
      },
    })
  })
  await login(page)
  const prompts: any[] = []
  page.on('request', (r) => {
    if (r.url().endsWith('/playground/chat/completions')) prompts.push(r.postDataJSON())
  })
  const area = page.locator('textarea')
  await area.fill('整理')
  await area.press('Shift+Enter')
  await area.dispatchEvent('keydown', { key: 'Enter', isComposing: true })
  expect(prompts.length).toBe(0)
  await button(page, '深度思考').click()
  const response = page.waitForResponse((r) => r.url().endsWith('/playground/chat/completions'))
  await send(page, '测试纪要')
  const rid = (await response).headers()['x-request-id']
  await expect(page.locator('.answer')).toContainText('会议纪要')
  await expect(button(page, '停止生成')).toBeVisible()
  await expect(page.locator('.thought')).toContainText('先明确')
  await page.locator('.thought summary').click()
  await expect(page.locator('.thought p')).toBeVisible()
  const current = await (await page.request.get('/api/v1/me/usage?group_by=all')).json()
  expect(Number(current.items[0].reserved_tokens)).toBeGreaterThan(0)
  await expect(page.locator('.bill')).toContainText('模拟用量')
  await expect(page.locator('.answer')).not.toContainText('先明确')
  await expect(page.locator('.answer table')).toBeVisible()
  await expect(page.locator('.answer .katex')).toBeVisible()
  await button(page, '复制代码').click()
  expect(await page.evaluate(async () => (await navigator.clipboard.readText()).includes('print('))).toBe(
    true,
  )
  await button(page, '复制回答').click()
  expect(
    await page.evaluate(async () => {
      const s = await navigator.clipboard.readText()
      return s.includes('会议纪要') && !s.includes('先明确')
    }),
  ).toBe(true)
  await page.evaluate(() => navigator.clipboard.writeText(''))
  const fact = await (await page.request.get('/api/v1/me/requests/' + rid)).json()
  expect(fact.channel).toBe('playground')
  expect(fact.status).toBe('succeeded')
  expect(fact.total_tokens).toBe(fact.input_tokens + fact.output_tokens)
  await expect(page.locator('.bill')).toContainText(fact.total_tokens + ' Token')
  const report = await (await page.request.get('/api/v1/me/usage?group_by=all')).json()
  expect(Number(report.items[0].actual_tokens)).toBe(fact.total_tokens)
  await button(page, '深度思考').click()
  await send(page, '简化')
  // F3 renders a turn only after registration. Wait for the second stream, not the first answer.
  await expect(page.locator('.answer')).toHaveCount(2)
  await expect(page.locator('.answer').nth(1)).toContainText('会议纪要')
  await button(page, '停止生成').click()
  await expect(page.locator('.notice')).toContainText('已停止')
  await expect(page.locator('.answer').last()).toContainText('会议纪要')
  await expect(page.locator('.bill').last()).toContainText('已断开')
  await page.reload()
  await expect(page.locator('.answer').nth(1)).toContainText('会议纪要')
  await expect(page.locator('.notice')).toContainText('已停止')
  await expect(page.locator('.thought')).toHaveCount(0)
  expect(prompts).toHaveLength(2)
  expect(prompts[0].chat_template_kwargs.enable_thinking).toBe(true)
  expect(prompts[1].chat_template_kwargs.enable_thinking).toBe(false)
  expect(prompts[1].messages).toEqual([{ role: 'user', content: '简化' }])
  expect(prompts[1].thread.id).toBeTruthy()
  expect(JSON.stringify(prompts[1])).not.toContain('先明确')
  await expect
    .poll(
      async () =>
        (await (await page.request.get('http://127.0.0.1:18280/internal/concurrency')).json()).global,
    )
    .toBe(0)
  await removeActive(page)
  await button(page, '确认删除').click()
  await expect(page.locator('.question')).toHaveCount(0)
  await expect(page.locator('.question')).toHaveCount(0)
  await send(page, '刷新前')
  await expect(page.locator('.answer')).toContainText('会议纪要')
  await page.reload()
  await expect(page.locator('textarea')).toBeEnabled()
  await expect(page.locator('.question')).toContainText('刷新前')
  expect(prompts).toHaveLength(3)
  await area.fill('隐私草稿')
  await logout(page)
  await login(page, 'developer')
  await expect(area).toHaveValue('')
  expect(await page.evaluate(() => [localStorage.length, sessionStorage.length])).toEqual([0, 0])
})
test('错误、限额和断流不重发', async ({ page }) => {
  await login(page)
  let count = 0
  for (const [status, message] of [
    [429, '频繁'],
    [504, '超时'],
    [200, '中断'],
  ] as const) {
    await page.route(
      endpoint,
      (route) => {
        count++
        return route.fulfill({ status, contentType: 'text/event-stream', body: 'data: {}\n\n' })
      },
      { times: 1 },
    )
    await send(page, '合成')
    await expect(page.locator('.notice').last()).toContainText(message)
  }
  await button(page, '新建对话').click()
  await send(page, 'x'.repeat(66000))
  await expect(page.locator('.notice')).toContainText('字节')
  expect(count).toBe(3)
  await send(page, 'a'.repeat(17000))
  await expect(page.locator('.notice')).toContainText('上下文')
  await button(page, '回答长度').click()
  await expect(page.getByRole('dialog')).toHaveCount(0)
  await expect(page.getByRole('menuitem')).toHaveCount(2)
  await page.keyboard.press('Escape')
  const limit = (await (await page.request.get('/api/v1/me/models')).json()).items[0].max_output_tokens
  expect(limit).toBe(4096)
  await page.route(
    endpoint,
    async (route) => {
      const req = route.request()
      const upstream = await route.fetch({ postData: { ...req.postDataJSON(), max_tokens: limit + 1 } })
      await route.fulfill({ response: upstream })
    },
    { times: 1 },
  )
  await send(page, '超出限制')
  await expect(page.locator('article').last().locator('.notice')).toContainText('参数')
  await expect(page.locator('textarea')).toHaveValue('超出限制')
})
test('授权文档、Key 一次复制、删除和会话隔离', async ({ page }) => {
  await page.addInitScript(() =>
    Object.defineProperty(navigator, 'clipboard', {
      value: {
        writeText: async (s: string) => {
          if (s === document.querySelector('#secret')?.textContent) document.body.dataset.copied = 'true'
        },
      },
    }),
  )
  await login(page)
  await page.goto('/workspace/docs')
  await expect(page.locator('.tabs button')).toHaveCount(1)
  await expect(page.locator('.sample')).toContainText('HUAXIN_API_KEY')
  await expect(page.locator('.sample')).toContainText('qwen3.8-27b')
  await page.goto('/workspace/api-keys')
  await button(page, '创建 Key').click()
  await page.locator('#keyname').fill('测试密钥')
  await page.getByText('千问3.8', { exact: true }).click()
  await button(page, '确认签发').click()
  await button(page, '复制完整 Key').click()
  expect(
    await page.evaluate(
      () =>
        document.body.dataset.copied === 'true' && localStorage.length === 0 && sessionStorage.length === 0,
    ),
  ).toBe(true)
  await button(page, '我已保存').click()
  await expect(page.locator('#secret')).toHaveCount(0)
  await button(page, '删除').click()
  await button(page, '确认删除').click()
  await expect(page.locator('.el-table__body')).toContainText('已删除')
  await logout(page)
  await login(page, 'developer')
  await page.goto('/workspace/docs')
  await expect(page.locator('.tabs button')).toHaveCount(2)
  await expect(page.locator('.tabs')).toContainText('embedding')
  await expect(page.locator('.tabs')).not.toContainText('reranker')
  await page.goto('/workspace/api-keys')
  await expect(page.locator('.el-table')).not.toContainText('测试密钥')
})
test('管理员切换、统计筛选与五页四种窗口', async ({ page }) => {
  test.setTimeout(220000)
  const errors: string[] = []
  page.on('pageerror', (e) => errors.push(e.name))
  await login(page, 'admin')
  await send(page, '整理一份会议纪要，列出行动项。')
  await expect(page.locator('.bill')).toContainText('模拟用量')
  for (const path of ['chat', 'api-keys', 'usage', 'docs', 'profile']) {
    if (path !== 'chat') await page.goto('/workspace/' + path)
    const target = {
      chat: '.bill',
      'api-keys': '.el-table__row',
      usage: 'canvas',
      docs: '.sample',
      profile: '.intro',
    }[path]!
    await expect(page.locator(target).first()).toBeVisible()
    if (path === 'docs') await expect(page.locator('.tabs button')).toHaveCount(3)
    if (path === 'usage') {
      const actual = await (await page.request.get('/api/v1/me/usage?group_by=all')).json()
      await expect(page.locator('.kpi strong').first()).toHaveText(String(actual.items[0].request_count))
      await expect(page.locator('.stats')).toContainText('未知 1')
      await expect(page.locator('.el-table__row').first()).toBeVisible()
    }
    for (const [width, height] of [
      [1440, 900],
      [1920, 1080],
      [1024, 768],
      [390, 844],
    ]) {
      await page.setViewportSize({ width, height })
      await page.waitForTimeout(420)
      await expect(page.locator('.mock-label')).toBeVisible()
      expect(
        await page.evaluate(() => document.documentElement.scrollWidth - innerWidth),
        path + width,
      ).toBeLessThanOrEqual(1)
      await page.screenshot({
        path: '../evidence/phase6b/regression/flows/' + width + '-' + path + '.png',
        animations: 'disabled',
      })
    }
    await page.setViewportSize({ width: 1440, height: 900 })
    if (path === 'usage') {
      await button(page, '近 30 天').click()
      await page.locator('.selectors .el-select').first().click()
      await page.getByRole('option', { name: '千问3.8' }).click()
      await page.locator('.selectors .el-select').last().click()
      await page.getByRole('option').filter({ hasText: '集成验证' }).click()
      await expect(page.locator('.el-table__row').first()).toContainText('千问3.8')
      await button(page, '详情').first().click()
      await expect(page.getByRole('dialog')).toContainText('请求编号')
      await expect(page.getByRole('dialog')).toContainText('API Key')
      await page.keyboard.press('Escape')
    }
  }
  await page.getByRole('link', { name: '管理控制台' }).click()
  await expect(page).toHaveURL(/\/admin\/dashboard$/)
  expect(errors).toEqual([])
})

test('跨标签退出清空草稿、终止在途流', async ({ page, context }) => {
  await login(page)
  const other = await context.newPage()
  await other.goto('/workspace/chat')
  await expect(other.locator('textarea')).toBeEnabled()
  await send(other, '仅当前会话')
  await expect(other.locator('.answer')).toContainText('会议纪要')
  await logout(page)
  await expect(other).toHaveURL(/\/login$/)
  await expect(other.locator('.answer')).toHaveCount(0)
  await expect
    .poll(
      async () =>
        (await (await page.request.get('http://127.0.0.1:18280/internal/concurrency')).json()).global,
    )
    .toBe(0)
})
test('结算查询有限轮询，手工刷新不重新发起推理', async ({ page }) => {
  // The employee disconnect scenarios legitimately trip the unknown-usage guard.
  // Use the independently authorized developer fixture for this successful settlement.
  await login(page, 'developer')
  let submits = 0,
    lookups = 0
  page.on('request', (r) => {
    if (r.url().endsWith('/playground/chat/completions')) submits++
  })
  await page.route('**/api/v1/me/requests/*', async (route) => {
    if (++lookups <= 4) await route.fulfill({ json: { status: 'in_progress' } })
    else await route.continue()
  })
  await send(page, '结算对照')
  await expect(page.locator('.bill')).toContainText('结算中')
  await expect(button(page, '刷新结算')).toBeVisible()
  expect(lookups).toBe(4)
  await button(page, '刷新结算').click()
  await expect(page.locator('.bill')).toContainText('模拟用量')
  expect(submits).toBe(1)
})

test('生成设置在四种窗口可操作，按下一次请求生效', async ({ page }) => {
  await login(page, 'developer')
  const posted: any[] = []
  page.on('request', (r) => {
    if (r.url().endsWith('/playground/chat/completions')) posted.push(r.postDataJSON())
  })
  const param = button(page, '回答长度')
  const quick = button(page, '深度思考')
  await expect(quick).toHaveAttribute('aria-pressed','false')
  await expect(quick).toHaveText('深度思考')
  await expect(param).toContainText('自动')
  await expect(page.locator('.budget,.generation-panel,.reply-options,.composer input[type=number]')).toHaveCount(0)
  await expect(button(page,'参数')).toHaveCount(0)
  const panel=page.locator('.length-menu:visible')
  for(const [width,height] of [[1440,900],[1920,1080],[1024,768],[390,844]]){
    await page.setViewportSize({width,height})
    await param.click()
    await expect(panel).toBeInViewport({ratio:1})
    await expect(page.getByRole('menuitem',{name:'自动'})).toBeVisible()
    await expect(page.getByRole('menuitem',{name:'简洁'})).toBeVisible()
    await expect(button(page,'发送')).toBeInViewport()
    await page.screenshot({path:'../evidence/phase6b/regression/flows/'+width+'-length.png',animations:'disabled'})
    await page.keyboard.press('Escape')
    await expect(panel).toHaveCount(0)
  }
  await page.setViewportSize({width:1440,height:900})
  await send(page,'普通回答')
  await expect(param).toBeDisabled()
  await expect(page.locator('.bill')).toContainText('模拟用量')
  expect(posted[0]).toMatchObject({model:'qwen3.8-27b',temperature:0.7,top_p:0.9,chat_template_kwargs:{enable_thinking:false}})
  expect(posted[0]).not.toHaveProperty('max_tokens')
  await quick.click()
  await param.click()
  await page.getByRole('menuitem',{name:'简洁'}).click()
  await expect(panel).toHaveCount(0)
  await page.locator('.composer').screenshot({path:'../evidence/phase6b/regression/flows/composer.png'})
  await expect(quick).toHaveAttribute('aria-pressed','true')
  await expect(param).toContainText('简洁')
  await send(page,'简洁回答')
  await expect(page.locator('.bill')).toHaveCount(2)
  await expect(page.locator('.bill').last()).toContainText('模拟用量')
  expect(posted[1]).toMatchObject({model:'qwen3.8-27b',temperature:0.7,top_p:0.9,max_tokens:256,chat_template_kwargs:{enable_thinking:true}})
  await quick.click()
  await expect(quick).toHaveAttribute('aria-pressed','false')
  await param.click()
  await page.getByRole('menuitem',{name:'自动'}).click()
  await expect(param).toContainText('自动')
  await quick.click()
  await param.click()
  await page.getByRole('menuitem',{name:'简洁'}).click()
  await page.reload()
  await expect(quick).toHaveAttribute('aria-pressed','false')
  await expect(param).toContainText('自动')
  expect(posted).toHaveLength(2)
})
test('收紧后的模型目录限定回答长度和默认采样值', async ({ page }) => {
  await page.route('**/api/v1/me/models', async (route) => {
    const response = await route.fetch()
    const json = await response.json()
    const m = json.items.find((x: any) => x.model_type === 'llm')
    m.max_output_tokens = 380
    m.temperature.max = 0.75
    await route.fulfill({ response, json })
  })
  await login(page)
  await button(page,'回答长度').click()
  await expect(page.getByRole('menuitem',{name:'简洁'})).toBeVisible()
  await expect(page.getByRole('dialog')).toHaveCount(0)
  await page.keyboard.press('Escape')
  await expect(page.locator('.composer')).not.toContainText('380 Token')
  await page.route('**/api/v1/me/models',async route=>{
    const response=await route.fetch()
    const json=await response.json()
    Object.assign(json.items[0],{max_output_tokens:128,thinking_supported:false})
    await route.fulfill({response,json})
  })
  await page.reload()
  await expect(page.locator('.budget')).toHaveCount(0)
  await expect(button(page,'深度思考')).toBeDisabled()
  await expect(button(page,'回答长度')).toBeDisabled()
  await expect(button(page,'回答长度')).toHaveText('自动')
})

test('简洁档按真实 Gateway 预检剩余量缩小输出',async({page})=>{
  await login(page)
  await button(page,'新建对话').click()
  await button(page,'回答长度').click()
  await page.getByRole('menuitem',{name:'简洁'}).click()
  const snapshot=page.waitForResponse(r=>r.url().endsWith('/playground/context'))
  const request=page.waitForRequest(r=>r.url().endsWith('/playground/chat/completions'))
  await send(page,'Z'.repeat(16250))
  const snap=await (await snapshot).json()
  expect(snap.max_tokens).toBeLessThan(256)
  expect(snap.max_tokens+snap.prompt_tokens).toBe(16384)
  expect((await request).postDataJSON().max_tokens).toBe(snap.max_tokens)
  await expect(page.locator('.bill').last()).toBeVisible()
})

test('临时附件、范围、拖入、粘贴、追问与清理', async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 900 })
  // Earlier employee disconnect tests exercise the metering guard. Keep it active.
  await login(page, 'developer')
  const uploader = page.locator('input[type=file]')
  await expect(uploader).toHaveAttribute('accept', /\.pdf/)
  await uploader.setInputFiles({
    name: '联调记录.md',
    mimeType: 'text/markdown',
    buffer: Buffer.from('# 部署\n服务器就绪\n# 验收\n接口错误 502'),
  })
  await expect(page.locator('.tray')).toContainText('2/2 段')
  await page.locator('.tray summary').click()
  await page.getByLabel('关键词').fill('验收')
  await button(page, '筛选并勾选').click()
  await expect(page.locator('.tray')).toContainText('1/2 段')
  await page.locator('.tray summary').click()
  await page.evaluate(async () => {
    const transfer = new DataTransfer()
    transfer.items.add(new File(['时间,状态\n10:00,502'], '检测结果.csv', { type: 'text/csv' }))
    document
      .querySelector('.chat-room')!
      .dispatchEvent(new DragEvent('drop', { dataTransfer: transfer, bubbles: true }))
    const c = document.createElement('canvas')
    c.width = 740
    c.height = 175
    const ctx = c.getContext('2d')!
    ctx.fillStyle = '#fff'
    ctx.fillRect(0, 0, c.width, c.height)
    ctx.font = 'bold 72px Arial'
    ctx.fillStyle = '#0e3571'
    ctx.fillText('TEST ERROR 502', 40, 110)
    const image = await new Promise<Blob>((resolve) => c.toBlob((blob) => resolve(blob!)))
    const data = new DataTransfer()
    data.items.add(new File([image], '错误截图.png', { type: 'image/png' }))
    document
      .querySelector('textarea')!
      .dispatchEvent(new ClipboardEvent('paste', { clipboardData: data, bubbles: true }))
  })
  await expect(page.locator('.tray')).toContainText('OCR', { timeout: 14000 })
  await expect(page.locator('.tray img')).toBeVisible()
  await page.locator('textarea').fill('请对照验收记录和截图，找出共同的报错信息。')
  await button(page, '检查上下文').click()
  await expect(page.locator('.budget')).toContainText('已检查，可发送')
  await page.screenshot({ path: '../evidence/phase6b/regression/flows/files-1440.png', animations: 'disabled' })
  await page.setViewportSize({ width: 390, height: 844 })
  await page.screenshot({ path: '../evidence/phase6b/regression/flows/files-mobile.png', animations: 'disabled' })
  await page.setViewportSize({ width: 1440, height: 900 })
  await button(page, '发送').click()
  await expect(page.locator('.bill')).toContainText('模拟用量')
  await send(page, '请补充具体位置。')
  await expect(page.locator('.bill')).toHaveCount(2)
  await expect(page.locator('.bill').last()).toContainText('模拟用量')
  await expect(page.locator('.sources')).toHaveCount(2)
  await expect(page.locator('.file')).toHaveCount(0)
  await expect(page.locator('.sent-file')).toHaveCount(3)
  await page.locator('.private-image img').click()
  await expect(page.locator('.el-image-viewer__wrapper')).toBeVisible()
  await page.keyboard.press('Escape')
  await expect(page.locator('.el-image-viewer__wrapper')).toHaveCount(0)
  await page.locator('.pick-bound').click()
  await page.getByLabel(/错误截图.png/).uncheck()
  await expect(page.locator('.pick-bound')).toContainText('2 / 3')
  await removeActive(page)
  await button(page, '确认删除').click()
  await expect(page.locator('.question')).toHaveCount(0)
  await expect(page.locator('.file')).toHaveCount(0)
  await logout(page)
})

test('长文档自动定位与分批摘要确认', async ({ page }) => {
  await login(page, 'developer')
  const file = page.locator('input[type=file]')
  await expect(file).toHaveAttribute('accept', /\.md/)
  const chapters = Array.from(
    { length: 31 },
    (_, i) =>
      '# 第' +
      (i + 1) +
      '章 ' +
      (i === 26 ? '夜间交通补贴 87 元' : '考勤') +
      '\n' +
      '员工每周办理考勤登记。'.repeat(19),
  ).join('\n')
  await file.setInputFiles({
    name: '合成员工手册.md',
    mimeType: 'text/markdown',
    buffer: Buffer.from(chapters),
  })
  await expect(page.locator('.tray')).toContainText('已就绪')
  const posted: any[] = []
  page.on('request', (req) => {
    if (req.url().endsWith('/playground/chat/completions')) posted.push(req.postDataJSON())
  })
  await send(page, '这是什么文档？')
  await expect(page.locator('.sources')).toContainText('文档概览')
  await expect(page.locator('.sources')).toContainText('部分内容')
  await expect(page.locator('.bill')).toContainText('模拟用量')
  await send(page, '第二十七章里有什么？')
  await expect(page.locator('.bill')).toHaveCount(2)
  await expect(page.locator('.evidence').last()).toContainText('第27章')
  expect(posted.length).toBe(2)
  await send(page, '请总结全文')
  await expect(page.locator('.confirm')).toContainText('分批处理')
  expect(posted.length).toBe(2)
  await button(page, '调整范围').click()
  await expect(page.locator('textarea')).toHaveValue('请总结全文')
  await button(page, '发送').click()
  await button(page, '确认分析').click()
  await expect(page.locator('.hint[role=status]')).toContainText('正在分段分析')
  await expect(page.locator('.bill').last()).toContainText('合计', { timeout: 45000 })
  expect(posted.slice(2).map((x) => x.step)).toEqual([0, 1, 2])
  expect(posted.every((x) => !!x.analysis_id && !x.messages)).toBeTruthy()
  await removeActive(page)
  await button(page, '确认删除').click()
  await expect(page.locator('.question')).toHaveCount(0)
  await logout(page)
})

test('登记即清空、历史恢复与文件继续追问', async ({ page }) => {
  await login(page, 'developer')
  let total = 0
  page.on('request', (r) => {
    if (r.url().endsWith('chat/completions')) total++
  })
  await page.locator('input[type=file]').setInputFiles({
    name: '差旅标准.md',
    mimeType: 'text/markdown',
    buffer: Buffer.from('夜间交通补贴每人每天87元。'),
  })
  await expect(page.locator('.tray')).toContainText('已就绪')
  await send(page, '整理差旅制度')
  await expect(page.locator('.sent-file')).toContainText('差旅标准.md')
  await expect(page.locator('textarea')).toHaveValue('')
  await expect(page.locator('.tray')).toHaveCount(0)
  await expect(button(page, '停止生成')).toBeVisible()
  const side = (await page.locator('aside').boundingBox())!
  expect(side.width).toBeGreaterThanOrEqual(250)
  expect(side.width).toBeLessThanOrEqual(280)
  expect((await page.locator('.chat-room').boundingBox())!.x).toBeCloseTo(side.width,0)
  await page.screenshot({ path: '../evidence/phase6b/regression/flows/conversation-registered.png' })
  await expect(page.locator('.bill')).toContainText('模拟用量')
  await button(page, '新建对话').click()
  await expect(page.locator('.bound-area')).toHaveCount(0)
  await expect(page.locator('.question')).toHaveCount(0)
  await page.locator('.past').filter({ hasText: '整理差旅制度' }).getByLabel('对话操作').click()
  await page.getByRole('menuitem', { name: '重命名' }).click()
  await page.locator('.el-message-box input').fill('差旅报销与补贴')
  await button(page, '保存').click()
  await page.getByPlaceholder('搜索对话标题').fill('差旅报销')
  await page.locator('.past .open', { hasText: '差旅报销与补贴' }).click()
  await expect(page.locator('.sent-file')).toBeVisible()
  await page.reload()
  await expect(page.locator('.question')).toContainText('整理差旅制度')
  await logout(page)
  await login(page, 'developer')
  await page.locator('.past .open', { hasText: '差旅报销与补贴' }).click()
  await expect(page.locator('.sent-file')).toContainText('差旅标准.md')
  expect(total).toBe(1)
  await page.setViewportSize({ width: 1440, height: 1180 })
  await page.screenshot({ path: '../evidence/phase6b/regression/flows/conversation-history.png' })
  await send(page, '夜间交通补贴标准是多少？')
  await expect(page.locator('.bill')).toHaveCount(2)
  await expect(page.locator('.bill').last()).toContainText('模拟用量')
  await expect(page.locator('.sources').last()).toContainText('差旅标准.md')
  expect(total).toBe(2)
  await page.screenshot({ path: '../evidence/phase6b/regression/flows/conversation-reopened.png' })
  await button(page, '收起侧栏').click()
  await button(page, '展开侧栏').click()
  await removeActive(page)
  await button(page, '取消').click()
  await expect(page.locator('.question')).toHaveCount(2)
  await removeActive(page)
  await button(page, '确认删除').click()
  await expect(page.locator('.question')).toHaveCount(0)
  await expect(page.locator('.past', { hasText: '差旅报销与补贴' })).toHaveCount(0)
})
