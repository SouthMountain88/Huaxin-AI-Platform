// Interactive Windows review only. Same isolated Mock fixture as Chrome E2E.
import { existsSync, mkdtempSync, readdirSync, rmdirSync, mkdirSync, writeFileSync, unlinkSync } from 'node:fs'
import { execFileSync } from 'node:child_process'
import { resolve, join } from 'node:path'
import { setTimeout as sleep } from 'node:timers/promises'
import setup from './setup.ts'

if(process.platform!=='win32') throw Error('Requires Windows DPAPI')
const base=resolve('../.local/ui-preview')
mkdirSync(base,{recursive:true})
const flag=join(base,'stop')
const secret=join(base,'manual.dpapi')
if(existsSync(secret)||existsSync(flag)) throw Error('Review already running or stale stop marker')
process.env.HX_CONVERSATION_DIR=mkdtempSync(join(base,'attachments-'))
const close=await setup()
try{
  const encrypted=execFileSync('powershell.exe',['-NoProfile','-Command',
    '$env:PSModulePath="$PSHOME/Modules"; ConvertTo-SecureString $env:HX_BROWSER_INITIAL -AsPlainText -Force | ConvertFrom-SecureString'],
    {windowsHide:true,encoding:'utf8'})
  writeFileSync(secret,encrypted.trim(),{flag:'wx'})
  delete process.env.HX_BROWSER_INITIAL
  console.log('READY http://127.0.0.1:18283/login demo300 employee_'+process.env.HX_BROWSER_SUFFIX)
  while(!existsSync(flag)) await sleep(1250)
}finally{
  await close()
  if(existsSync(secret)) unlinkSync(secret)
  if(existsSync(flag)) unlinkSync(flag)
  const folder=process.env.HX_CONVERSATION_DIR
  for(const f of readdirSync(folder,{withFileTypes:true})){
    if(f.isFile() && /^[a-f0-9]{32}\.json$/.test(f.name)) unlinkSync(join(folder,f.name))
  }
  rmdirSync(folder)
  console.log('STOPPED')
}
