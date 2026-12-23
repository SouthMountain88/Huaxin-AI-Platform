import {test,expect,chromium,type Page} from '@playwright/test'
import {createHash} from 'node:crypto'
import {readFile} from 'node:fs/promises'
import {execFileSync} from 'node:child_process'
import {mkdtemp,rm,mkdir,writeFile} from 'node:fs/promises'
import {tmpdir} from 'node:os'
import {join} from 'node:path'
const origin='http://127.0.0.1:18283'
async function login(page:Page){
  await page.goto(origin+'/login')
  await page.locator('#username').fill('office_'+process.env.HX_BROWSER_SUFFIX)
  await page.locator('#password').fill(process.env.HX_BROWSER_INITIAL!)
  await page.getByRole('button',{name:'登录',exact:true}).click()
  await expect(page.locator('.dock small')).toContainText('内部部署模型 · 问答及处理后的附件保存在本人历史，可删除对话清除')
}
async function send(page:Page,text:string){
  await page.locator('textarea').fill(text)
  await page.getByRole('button',{name:'发送',exact:true}).click()
  await expect(page.locator('textarea')).toHaveValue('',{timeout:25000})
  await expect(page.locator('.output').last()).toContainText('已完成',{timeout:50000})
}
test('办公任务原件、四格式下载、历史恢复与修订',async({page})=>{
  test.setTimeout(180000)
  await login(page)
  const hashes=new Map<string,string>()
  page.on('response',async res=>{
    if(res.url().includes('/office/jobs/')&&res.status()===200){
      const data=await res.json().catch(()=>null)
      for(const f of data?.files||[])hashes.set(f.download,f.sha256)
    }
  })
  page.on('pageerror',e=>console.log(e.message))
  const upload=page.locator('input[type=file]')
  const files=JSON.parse(execFileSync('../backend/.venv/Scripts/python.exe',['-c',`import io,json,base64
from pptx import Presentation
from openpyxl import Workbook
p=Presentation()
p.slides.add_slide(p.slide_layouts[0]).shapes.title.text="操作前检查防护用品"
w=Workbook()
for row in [["部门","金额"],["甲",12],["乙",14]]:w.active.append(row)
def encode(doc):
 b=io.BytesIO();doc.save(b);return base64.b64encode(b.getvalue()).decode()
print(json.dumps([encode(p),encode(w)]))`],{encoding:'utf8'}))
  const samples=join(process.cwd(),'../.local/a1/downloads')
  await mkdir(samples,{recursive:true})
  await writeFile(join(samples,'data.xlsx'),Buffer.from(files[1],'base64'))
  await writeFile(join(samples,'safety.pptx'),Buffer.from(files[0],'base64'))
  async function download(a:import('@playwright/test').Locator,name:string){
    const done=page.waitForEvent('download')
    await a.click()
    const d=await done
    expect(await d.failure()).toBeNull()
    expect(d.suggestedFilename()).toMatch(/[\u4e00-\u9fff]/)
    const hash=createHash('sha256').update(await readFile(await d.path())).digest('hex')
    expect(hash).toBe(hashes.get((await a.getAttribute('href'))!))
    console.log(name,d.suggestedFilename(),hash)
    await d.saveAs(join(samples,name+'.'+d.suggestedFilename().split('.').pop()))
    await d.delete()
  }
  async function attach(name:string,i:number){
    await upload.setInputFiles({name,mimeType:'application/octet-stream',buffer:Buffer.from(files[i],'base64')})
  }
  await attach('safety.pptx',0)
  await send(page,'根据附件生成 Word 培训手册')
  await expect(page.locator('.office-source a')).toHaveText('safety.pptx')
  await expect(page.locator('.asset strong')).toHaveText(['DOCX'])
  await expect(page.locator('.output')).toHaveCount(1)
  await expect(page.locator('.output .status')).toHaveAttribute('aria-expanded','false')
  await page.locator('.output .status').click()
  await expect(page.locator('.steps')).toContainText('生成并检查 Word')
  await page.locator('.output .status').click()
  await expect(page.getByText('保存原件',{exact:true})).toHaveCount(0)
  await download(page.locator('.asset a').last(),'manual-v1')
  await page.reload()
  await expect(page.locator('.asset,.office-source a')).toHaveCount(2)
  await page.locator('.asset button').last().click()
  await page.getByRole('menuitem',{name:'引用并继续修改'}).click()
  await expect(page.locator('.refs')).toContainText('.docx')
  await send(page,'修改上一份 Word 手册，补充签到要求')
  await expect(page.locator('.asset').last()).toContainText('v2')
  await download(page.locator('.asset a').last(),'manual-v2')
  await expect(page.locator('.asset').last()).toContainText('_v2.docx')
  await page.screenshot({path:'../.local/a1/revision.png'})
  await attach('data.xlsx',1)
  await send(page,'统计金额列按部门分组生成 Excel、Word、PPT 和 PDF')
  await page.locator('.output').last().locator('.status').click()
  await expect(page.locator('.steps')).toContainText('计算指标')
  await page.locator('.output').last().locator('.status').click()
  await page.locator('.feed').evaluate(el=>el.scrollTop=el.scrollHeight)
  await page.screenshot({path:'../.local/a1/results.png'})
  await page.emulateMedia({colorScheme:'dark'})
  await page.setViewportSize({width:390,height:844})
  await expect(page.locator('html')).toHaveClass(/dark/)
  await page.locator('.feed').evaluate(el=>el.scrollTop=el.scrollHeight)
  await page.screenshot({path:'../.local/a1/mobile.png'})
  await expect(page.evaluate(()=>document.body.scrollWidth<=innerWidth)).resolves.toBeTruthy()
  await page.setViewportSize({width:1440,height:900})
  await page.emulateMedia({colorScheme:'light'})
  const result=page.locator('.output').last()
  await expect(result.locator('strong')).toHaveText(['XLSX','DOCX','PPTX','PDF'])
  for(const a of await result.locator('a').all()){
    await download(a,'report')
  }
  await send(page,'生成一份新员工安全培训PPT')
  await expect(result.locator('strong')).toHaveText('PPTX')
  await result.locator('.status').click()
  await expect(result.locator('.steps')).toContainText('规划幻灯片内容')
  await expect(result.locator('.steps')).toContainText('生成并检查幻灯片')
  await download(result.locator('a'),'training')
  const href=await result.locator('a').getAttribute('href')
  await page.getByRole('button',{name:'账号菜单'}).click()
  await page.getByRole('menuitem',{name:'退出登录'}).click()
  await expect(page).toHaveURL(/login$/)
  await login(page)
  await page.locator('.past').filter({hasText:'根据附件生成'}).first().click()
  await expect(page.locator('.asset,.office-source a')).toHaveCount(9)
  await result.locator('.asset button').click()
  await page.getByRole('menuitem',{name:'追问文件内容'}).click()
  await expect(page.locator('.tray .file')).toContainText('.pptx')
  await page.locator('textarea').fill('这份材料讲了什么？')
  await page.getByRole('button',{name:'发送',exact:true}).click()
  await expect(page.locator('.bill').last()).toContainText('模拟用量',{timeout:30000})
  await page.emulateMedia({colorScheme:'dark'})
  await page.setViewportSize({width:390,height:740})
  await expect(page.locator('html')).toHaveClass(/dark/)
  expect(await page.evaluate(()=>document.body.scrollWidth<=innerWidth && [...document.querySelectorAll('.asset a, .send')].every(a=>a.getBoundingClientRect().right<=innerWidth))).toBeTruthy()
  await page.setViewportSize({width:1440,height:900})
  const first=page.locator('.output').nth(1)
  const original=await first.locator('a').getAttribute('href')
  page.once('dialog',d=>d.accept())
  await first.getByLabel('任务操作').click()
  await page.getByRole('menuitem',{name:'删除任务'}).click()
  await expect.poll(()=>page.evaluate(async url=>(await fetch(url!)).status,original)).toEqual(404)
  const source=page.locator('.office-source a').first()
  const sourceUrl=await source.getAttribute('href')
  page.once('dialog',d=>d.accept())
  await page.getByLabel('原件操作').first().click()
  await page.getByRole('menuitem',{name:'删除原件'}).click()
  await expect.poll(()=>page.evaluate(async url=>(await fetch(url!)).status,sourceUrl)).toEqual(404)
  await expect(page.locator('.asset').first()).toContainText('DOCX')
  await page.locator('.past.active').getByLabel('对话操作').click()
  await page.getByRole('menuitem',{name:'删除对话'}).click()
  await page.getByRole('button',{name:'确认删除',exact:true}).click()
  await expect.poll(()=>page.evaluate(async url=>(await fetch(url!)).status,href)).toEqual(404)
})
test('Chrome 重启恢复和 Cookie 清除',async()=>{
 const dir=await mkdtemp(join(tmpdir(),'hx76-'))
 const launch=()=>chromium.launchPersistentContext(dir,{channel:'chrome',headless:true})
 let ctx=await launch()
 try{
   await login(ctx.pages()[0])
   await ctx.close()
   ctx=await launch()
   const page=ctx.pages()[0]
   await page.goto(origin+'/workspace/chat')
   await expect(page.locator('.dock small')).toContainText('内部部署模型 · 问答及处理后的附件保存在本人历史，可删除对话清除')
   const clean=await chromium.launch({channel:'chrome',headless:true})
  try{
   const other=await clean.newPage()
   await other.goto(origin+'/workspace/chat')
   await expect(other).toHaveURL(/login$/)
  }finally{await clean.close()}
  await ctx.clearCookies()
   await page.reload()
   await expect(page).toHaveURL(/login$/)
 }finally{await ctx.close();await rm(dir,{recursive:true,force:true})}
})

test('部署标签和跨标签撤销，不向外部模型发送数据',async({page,context})=>{
  await login(page)
  const second=await context.newPage()
  let deployment='external'
  await second.route('**/api/v1/me/models',async route=>{
    const response=await route.fetch()
    const json=await response.json()
    for(const m of json.items)m.deployment=deployment
    await route.fulfill({response,json})
  })
  await second.goto(origin+'/workspace/chat')
  await expect(second.locator('.dock small')).toContainText('非内部模型 · 请勿输入敏感信息')
  await expect(second.locator('textarea')).toBeEnabled()
  const warning='非内部模型 · 请勿输入敏感信息 · 问答及处理后的附件保存在本人历史，可删除对话清除'
  await expect(second.locator('.dock small')).toContainText(warning)
  deployment='unknown'
  await second.reload()
  await expect(second.locator('.dock small')).toContainText(warning)
  await page.getByRole('button',{name:'账号菜单'}).click()
  await page.getByRole('menuitem',{name:'退出登录'}).click()
  await expect(second).toHaveURL(/login$/)
})

test('Word 自然语言、实际批次、断线恢复及取消',async({page})=>{
 test.setTimeout(210000)
 await login(page)
 const material=execFileSync('../backend/.venv/Scripts/python.exe',['-c',`from docx import Document
import sys,io
d=Document()
for n in range(108):
 d.add_paragraph(f'第{n+1}项：'+ '升级阶段需备份文件、验证新版本和确认回退方案。'*4)
b=io.BytesIO()
d.save(b)
sys.stdout.buffer.write(b.getvalue())`])
 const attach=async()=>page.locator('input[type=file]').setInputFiles({name:'升级材料.docx',mimeType:'application/octet-stream',buffer:material})
 await attach()
 page.setDefaultTimeout(18000)
 const text='根据附件生成 Word 升级方案'
 await page.locator('textarea').fill(text)
 await page.getByRole('button',{name:'发送',exact:true}).click()
 const job=page.locator('.output').last()
 await expect(job).toBeVisible({timeout:35000})
 await expect(page.locator('.question')).toContainText(text)
 await expect(page.locator('.question')).toContainText('升级材料.docx')
 await expect(page.locator('.output')).toHaveCount(1)
 await page.route('**/office/jobs/*',route=>route.abort(),{times:1})
 await expect(job).toContainText('连接中断',{timeout:10000})
 await page.evaluate(()=>window.dispatchEvent(new Event('online')))
 await expect(job).not.toContainText('连接中断')
 await page.reload()
 await expect(job).toContainText('已完成',{timeout:55000})
 await expect(job).toContainText('平台升级方案.docx')
 await job.locator('.status').click()
 await expect(job.locator('.steps')).toContainText('处理长材料 · 第 1/')
 await expect(job.locator('.steps')).toContainText('整合分段内容')
 await page.getByRole('button',{name:'新建对话'}).click()
 await expect(page.locator('.output')).toHaveCount(0)
 await page.locator('.past').filter({hasText:'升级方案'}).first().click()
 await expect(job).toContainText('已完成')
 await expect(job.locator('.steps')).toHaveCount(0)
 await page.getByRole('button',{name:'新建对话'}).click()
 await page.locator('textarea').fill('生成新员工培训PPT')
 await page.getByRole('button',{name:'发送',exact:true}).click()
 await expect(job.getByText('取消任务')).toBeVisible()
 await expect(job.locator('header')).toContainText(/规划幻灯片|生成并检查幻灯片/)
 await page.screenshot({path:'../.local/a1/running.png'})
 await job.getByText('取消任务').click()
 await expect(job).toContainText('已取消')
 await expect(job.locator('a')).toHaveCount(0)
 await page.reload()
 await expect(job).toContainText('已取消')
})

test('受控状态回放：排队、失败与重新编辑',async({page})=>{
 await login(page)
 const text='生成业务培训PPT'
 const job={id:'queue-case',tool:'slides.write',status:'queued',instruction:text,files:[],request_ids:[],timeline:[],created_at:new Date().toISOString()}
 let failed=false
 await page.route('**/office/requests',r=>r.fulfill({json:job}))
 await page.route('**/office/jobs/queue-case',r=>r.fulfill({json:failed?{...job,status:'failed',error:'task_timeout'}:job}))
 await page.locator('textarea').fill(text)
 await page.getByRole('button',{name:'发送',exact:true}).click()
 const output=page.locator('.output')
 await expect(output).toContainText('排队中')
 failed=true
 await expect(output).toContainText('处理超时')
 await expect(output.locator('a')).toHaveCount(0)
 await output.getByText('重新编辑').click()
 await expect(page.locator('textarea')).toHaveValue(text)
})

test('附件问答导出 Word 后继续从同一回答生成 PPT 和表格', async ({page})=>{
  test.setTimeout(180000)
  await login(page)
  await page.locator('input[type=file]').setInputFiles({name:'员工手册.txt',mimeType:'text/plain',buffer:Buffer.from('员工请假前提交申请，获批后安排交接。')})
  await expect(page.locator('.tray .file')).toHaveCount(1)
  await page.locator('textarea').fill('请归纳附件中的请假制度')
  await page.getByRole('button',{name:'发送',exact:true}).click()
  await expect(page.locator('.bill').last()).toContainText('成功',{timeout:30000})
  let source=''
  for(const [q,ext] of [['以Word形式发我','docx'],['整理为ppt形式给我','pptx'],['把上面的内容做成表格','xlsx'],['给我一个PDF版本','pdf']]){
    const response=page.waitForResponse('**/office/requests')
    await send(page,q)
    const res=await response
    expect(res.ok()).toBeTruthy()
    const job=await res.json()
    const ref=job.plan.inputs[0].id
    expect(ref).toMatch(/^answer:/)
    if(!source)source=ref
    expect(ref).toBe(source)
    const card=page.locator('.output').last()
    const download=page.waitForEvent('download')
    await card.locator('.asset a').click()
    const file=await download
    expect(file.suggestedFilename().endsWith('.'+ext)).toBeTruthy()
    expect((await readFile(await file.path())).length).toBeGreaterThan(300)
    await file.delete()
    if(ext==='docx'){await page.reload();await expect(page.locator('.output').last()).toContainText('已完成')}
  }
})
