import { test, expect } from '@playwright/test'
import { mkdirSync, writeFileSync } from 'node:fs'
test('UI visual inventory',async({page})=>{
 test.skip(!process.env.HX_UI_CAPTURE)
 test.setTimeout(300000)
 page.setDefaultTimeout(12000)
 const before=process.env.HX_UI_CAPTURE==='before'
 const dir='../evidence/phase6b/regression/'+(before?'before':'after')
 const memory=process.env.HX_UI_CAPTURE==='memory'
 if(!memory) mkdirSync(dir,{recursive:true})
 const errors:string[]=[]
 const rows:object[]=[]
 page.on('pageerror',e=>errors.push(e.message.slice(0,120)))
 page.on('console',m=>{if(m.type()==='error'&&!/401|Unauthorized/.test(m.text())) errors.push(m.text().slice(0,100)+' '+new URL(m.location().url||'about:blank').pathname)})
 async function shot(name:string){
  for(const [width,height] of (before?[[1440,900]]:[[1440,900],[1920,1080],[1366,768],[1024,768],[768,1024],[390,844]])){
   await page.setViewportSize({width,height})
   await page.waitForTimeout(320)
   const issues=await page.evaluate(()=>{
    const bad:string[]=[]
    if(document.documentElement.scrollWidth>innerWidth+1)bad.push('horizontal overflow')
    for(const el of document.querySelectorAll('textarea,button[aria-label="发送"],.el-dialog,.el-drawer,.top .account,.el-table,.chat-room,canvas')){
     const r=el.getBoundingClientRect()
     if(!r.width||getComputedStyle(el).visibility==='hidden')continue
     if(r.x< -2 || r.right>innerWidth+2)bad.push(el.tagName+' outside '+Math.round(r.right))
     if(el.matches('.chat-room textarea,button[aria-label="发送"]') && (r.y<0 ||r.bottom>innerHeight+1))bad.push('composer')
    }
    return bad
   })
   rows.push({name,width,height,issues})
   if(issues.length) console.log(name,width,issues)
   await page.screenshot({path:memory?undefined:dir+'/'+name+'-'+width+'.png',animations:'disabled'})
   if(!memory) writeFileSync(dir+'/checks.json',JSON.stringify({rows,errors},null,2))
  }
  await page.setViewportSize({width:1440,height:900})
 }
 await page.goto('/login')
 await page.locator('#username').waitFor()
 await shot('login')
 await page.locator('#username').fill('demo300')
 await page.locator('#password').fill(process.env.HX_BROWSER_INITIAL!)
 await page.getByRole('button',{name:'登录',exact:true}).click()
 await page.locator('.device').first().waitFor()
 for(const k of ['dashboard','models','users','api-keys','usage','requests','settings','roles','audit-logs']){
  if(k!=='dashboard')await page.goto('/admin/'+k)
  await page.locator('h1').first().waitFor()
  await page.waitForTimeout(470)
  await shot('admin-'+k)
 }
 for(const k of ['chat','api-keys','usage','docs','profile']){
  await page.goto('/workspace/'+k)
  await page.locator(k==='chat'?'textarea':'h1').first().waitFor()
  await page.waitForTimeout(530)
  await shot('staff-'+k)
  if(k==='chat'){
    await page.locator('textarea').fill('整理会议纪要，提取决策和行动项')
    await page.locator('textarea').press('Enter')
    await page.locator('.bill').first().waitFor()
    await shot('history')
  }
 }
 console.log('visual checks',rows.length)
 expect(errors).toEqual([])
 expect(rows.filter((r:any)=>r.issues.length)).toEqual([])
})
