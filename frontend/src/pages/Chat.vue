<script setup lang="ts">
import { computed, watch, ref, shallowRef, nextTick, onMounted, onBeforeUnmount, reactive } from 'vue'
import {
  ArrowUp,
  Check,
  Document,
  Plus,
  CopyDocument,
  EditPen,
  Picture, DataAnalysis, ArrowDown,
  Reading,
} from '@element-plus/icons-vue'
import { api, streamHeaders, stamp } from '../api'
import { title, num } from '../console'
import { consume, explain } from '../stream'
import { render } from '../render'
import { copyText, submissionId } from '../copy'
import Mark from '../Mark.vue'

import { describe, fitHistory, type Analysis } from '../documents'
import PrivateImage from '../PrivateImage.vue'
import { chooseHistory, isPicture } from '../pictureRefs'
import FileTray from '../FileTray.vue'
import { defaults, lengths, valid, usageLabel, type Capabilities } from '../generation'
import { modelName } from '../modelName'
import { environment } from '../environment'

import OfficeCard from '../OfficeCard.vue'
import {deploymentNotice,problem,running,details,base,requestProblem,retryBody,retryKey,type Job,type Output} from '../office'
interface Model extends Capabilities {
  deployment?:string
  model_id: string
  model_type: string
  max_input_bytes: number
  max_output_tokens: number
  max_body_bytes: number
  max_context_tokens: number
  thinking_supported: boolean
  timeout_seconds: number
}
interface Turn {
  job?:Job
  files?: Bound[]
  created?: string
  omitted?: number
  coverage?: string
  plan?: Analysis
  progress?: string
  prior: number
  done: number
  prompt: string
  content: string
  reasoning: string
  html: string
  busy: boolean
  note: string
  complete: boolean
  rid?: string
  total?: number
  bill?: { status: string; total_tokens: number | null; token_source: string; latency_ms: number }
  pending?: boolean
}
const model = shallowRef<Model>(),
  error = ref(''),
  ready = ref(false),
  thinking = ref(false)
const options = reactive({ temperature: 0, top_p: 0, max_tokens: 0 })
const automatic = computed(() => options.max_tokens === model.value?.max_output_tokens)
const mock = computed(() => environment.value === 'local_mock')
const turns = ref<Turn[]>([]),
  input = ref(''),
  busy = ref(false),
  box = ref<HTMLTextAreaElement>(),
  feed = ref<HTMLElement>()
let request: AbortController | undefined,
  life = new AbortController()
const follow = ref(true)
function returnToBottom() {
  follow.value = true
  scroll()
}
const prompts = [
  { name:'文档总结', icon: Reading, text:'请总结文档的核心内容，提取关键数据并标注出处。' },
  { name:'图片分析', icon: Picture, text:'请描述图片中的关键信息，区分可见事实和推测。' },
  { name:'生成PPT', icon: EditPen, text:'请生成一份培训 PPT，主题是' },
  { name:'表格分析', icon: DataAnalysis, text:'统计金额列按部门分组生成 Excel、Word、PPT 和 PDF' },
]
onMounted(async () => {
  try {
    const { data } = await api.get('/me/models', { signal: life.signal })
    environment.value = data.profile
    const m: Model | undefined = data.items.find((m: Model) => m.model_type === 'llm')
    if (!m) {
      error.value = '尚未获得对话模型授权，请联系管理员'
      return
    }
    model.value = m
    Object.assign(options, defaults(m))
    if (history.state?.chat) await openChat(history.state.chat)
  } catch (e) {
    error.value = (e as Error).message
  } finally {
    ready.value = true
  }
})
function stop() {
  request?.abort()
}
function clear() {
  stop()
  tray.value?.clear()
  request = undefined
  life.abort()
  life = new AbortController()
  sources.value.clear()
  preparing.value=""
  retrying.value=false
  cited.value=[]
  turns.value = []
  input.value = ''
  busy.value = false
  follow.value = true
  if (model.value) error.value = ''
}
function fresh() {
  clear()
  reset()


  thinking.value = false
  if (model.value) Object.assign(options, defaults(model.value))
  box.value?.focus()
}
onBeforeUnmount(() => {
  clear()
  reset()
})
function track() {
  const e = feed.value!
  follow.value = e.scrollHeight - e.scrollTop - e.clientHeight < 72
}
function scroll() {
  nextTick(() => {
    if (feed.value && follow.value) feed.value.scrollTop = feed.value.scrollHeight
  })
}
function choose(text: string) {
  input.value = text
  box.value?.focus()
}
function snippet(e: MouseEvent) {
  const button = (e.target as HTMLElement).closest('button[data-copy]')
  const code = button?.parentElement?.nextElementSibling?.textContent
  if (code) void copyText(code)
}
function enter(e: KeyboardEvent) {
  if (e.isComposing || e.keyCode === 229 || e.shiftKey) return
  e.preventDefault()
  if (!e.repeat) box.value?.form?.requestSubmit()
}
async function settle(turn: Turn, signal: AbortSignal) {
  if (!turn.rid || turn.pending || signal.aborted) return
  turn.pending = true
  try {
    for (const ms of [0, 350, 800, 1600]) {
      if (ms)
        await new Promise<void>((resolve) => {
          const done = () => {
            clearTimeout(t)
            signal.removeEventListener('abort', done)
            resolve()
          }
          const t = setTimeout(done, ms)
          signal.addEventListener('abort', done, { once: true })
        })
      if (signal.aborted) return
      try {
        const { data } = await api.get('/me/requests/' + turn.rid, { signal })
        if (data.status !== 'in_progress') {
          turn.bill = data
          scroll()
          break
        }
      } catch (e) {
        if ((e as { status?: number }).status !== 404) break
      }
    }
  } finally {
    turn.pending = false
  }
}
const tray = ref<InstanceType<typeof FileTray>>()
interface Bound {
  id: string
  name: string
  size: number
  available: boolean
  parts: string[]
  selected?: number[]
}
const active = ref(''),
  revision = ref(0),

  opening = ref(false),
  bound = ref<Bound[]>([]),
  manual = ref<string[] | null>(null)
const drawer = ref(false)
const endpoint = '/playground/conversations'
const retrying=ref(false)
const locked = computed(() => busy.value || checking.value || opening.value || reading.value || retrying.value)
function remember(id: string) {
  active.value = id
  history.replaceState({ ...history.state, chat: id }, '')
}
function reset() {
  remember('')
  bound.value = []
  manual.value = null
  drawer.value = false
}
function removed(id: string) {
  if (id === active.value) fresh()
}
function applyFiles(files: Bound[]) {
  bound.value = files
  manual.value = null
}
async function openChat(id: string) {
  if (locked.value) return
  const signal = life.signal
  opening.value = true
  try {
    const { data } = await api.post(endpoint, { action: 'open', id }, { signal })
    if (signal.aborted) return
    clear()
    remember(id)
    const order: string[] = data.messages.flatMap((m: {details:{files?:Bound[]}}) => (m.details.files ?? []).map(f=>f.id))
    applyFiles(data.files.sort((a:Bound,b:Bound)=>order.indexOf(a.id)-order.indexOf(b.id)))
    for (let i = 0; i < data.messages.length; i += 2) {
      const u = data.messages[i],
        a = data.messages[i + 1]
      const plan: Analysis | undefined = u.details.plan.strategy ? u.details.plan : undefined
      const note =
        a.status === 'completed'
          ? ''
          : a.status === 'stopped'
            ? '已停止，回答未完成'
            : a.status === 'generating'
              ? '生成状态待确认，请稍后重新打开对话'
              : '生成未完成'
      turns.value.push({
        prompt: u.body,
        files: u.details.files,
        created: u.created,
        plan,
        coverage: plan ? describe(plan) : '',
        prior: a.details.prior ?? 0,
        done: a.details.batches ?? 0,
        content: a.body,
        reasoning: '',
        html: render(a.body),
        busy: false,
        note,
        complete: a.status === 'completed',
        rid: a.details.capability?undefined:a.request_id,
        bill: a.details.bill?.status ? a.details.bill : undefined,
        omitted: u.details.omitted,
      })
    }

    const current=life.signal
    const historyJobs=new Map<string,Job>()
    for(let offset=0;;offset+=100){
      const {data}=await api.get<{items:Job[]}>(base+'/jobs',{params:{conversation_id:id,offset},signal:current})
      if(current.aborted)return
      for(const job of data.items)historyJobs.set(job.id,job)
      if(data.items.length<100)break
    }
    for(const job of [...historyJobs.values()].reverse())appendJob(job)
    turns.value.sort((a,b)=>Date.parse(a.created!) - Date.parse(b.created!))
    scroll()
  } catch (e) {
    if (!life.signal.aborted) error.value = explain((e as { status: number }).status, (e as Error).message)
  } finally {
    opening.value = false
  }
}
const cited=ref<Output[]>([])
const reading=ref(false)
function selectOutput(f:Output){
  cited.value=cited.value.some(v=>v.id===f.id)?cited.value.filter(v=>v.id!==f.id):[...cited.value,f]
  box.value?.focus()
}
async function askAbout(f:Output){
  const signal=life.signal
  if(locked.value)return
  reading.value=true
  try{
    const res=await fetch(f.download,{signal})
    if(!res.ok)throw Error()
    const list=new DataTransfer()
    list.items.add(new File([await res.blob()],f.name,{type:res.headers.get('Content-Type')||''}))
    if(signal.aborted)return
    cited.value=cited.value.filter(x=>x.id!==f.id)
    reading.value=false
    await nextTick()
    if(!signal.aborted)tray.value?.add(list.files)
    box.value?.focus()
  }catch{if(!signal.aborted)error.value='无法读取该文件，请确认文件仍可下载'}finally{reading.value=false}
}
const sources=ref(new Map<string,{file:Output,task:string}>())
const preparing=ref('')
const unused=computed(()=>{
  const used=new Set(turns.value.flatMap(t=>t.job?.plan?.inputs.map(f=>f.id)||[]))
  return [...sources.value.values()].filter(s=>!used.has(s.file.id))
})
async function dropSource(id:string){
  const src=sources.value.get(id)
  if(!src||locked.value||!window.confirm('删除这份原件？原件下载链接将失效，已交付的成果会保留。'))return
  const signal=life.signal
  try{
    await api.delete(base+'/jobs/'+src.task,{signal})
    if(signal.aborted)return
    sources.value.delete(id)
    cited.value=cited.value.filter(x=>x.id!==id)
  }catch(e){if(!signal.aborted)error.value=problem((e as Error).message)}
}
function appendJob(job:Job){
  if(job.tool==='source.keep'){
    for(const file of job.files)sources.value.set(file.id,{file,task:job.id})
    return
  }
  turns.value.push({job,prompt:job.instruction||job.files[0]?.name||'文件处理',created:job.created_at,
    prior:0,done:0,content:'',reasoning:'',html:'',busy:false,note:'',complete:false})
}
const submissions=computed(()=>new Set(turns.value.flatMap(t=>t.job?[t.job.submission_id]:[])))
async function regenerate(job:Job){
  if(locked.value||!model.value||submissions.value.has(retryKey(job.id)))return
  const body=retryBody(job,active.value)
  if(!body)return
  const signal=life.signal
  retrying.value=true
  error.value=''
  try{
    const {data}=await api.post<Job & {route?:string,question?:string}>(base+'/requests',body,{signal})
    if(signal.aborted||active.value!==body.conversation_id)return
    if(data.route){
      error.value=data.question||'请重新编辑需求并选择所需文件。'
      return
    }
    if(data.conversation_id!==body.conversation_id||data.submission_id!==body.submission_id){
      error.value='任务状态待确认，请刷新查看。'
      return
    }
    if(!turns.value.some(t=>t.job?.id===data.id))appendJob(data)
    revision.value++
    returnToBottom()
  }catch(e){
    if(!signal.aborted)error.value=requestProblem(e)
  }finally{
    if(!signal.aborted)retrying.value=false
  }
}
function editJob(job:Job){
  if(locked.value||!job.instruction)return
  if(input.value&&input.value!==job.instruction&&!window.confirm('用原要求替换输入框里的文字？'))return
  // Preserve any in-progress upload or explicit selections in the composer.
  const refs=job.plan?.inputs||[]
  if(refs.length&&!cited.value.length&&!manual.value?.length&&!tray.value?.originals.length){
    const files=[...sources.value.values()].map(s=>s.file).concat(turns.value.flatMap(t=>t.job?.files||[]))
    const matched=refs.map(f=>files.find(file=>file.id===f.id))
    if(matched.every(f=>!!f))cited.value=matched
    else if(refs.every(f=>bound.value.some(b=>b.id===f.id)))manual.value=refs.map(f=>f.id)
    else window.alert('部分附件无法自动引用，请核对并重新选择附件。')
  }
  choose(job.instruction)
}
async function office(prompt:string){
  const signal=life.signal
  const originals=tray.value!.originals
  const refs=cited.value.map(f=>f.id)
  if(manual.value)refs.push(...manual.value)
  if(!refs.length && !/word|docx|ppt|pdf|演示稿|幻灯片|课件|excel|xlsx|表格|讲稿|解说稿|保留|签到|报告|生成|制作|写[一份]|撰写|做[一份成]|新建|创建|输出|导出|编写|起草|整理[成为]|重构|改编|编成|转[换成到为]|转\s*(?:PDF|PPT|Word|docx|演示稿)|编辑|替换|改为|改成|修改|修订|更新|再改|改写|补充|润色|增加一|追加|移到第|移动到第|调到第|统计|合计|求和|汇总|计算|平均值|处理一下|改一下|帮我处理/i.test(prompt))return false
  if(prompt.length>1600){error.value="办公指令请控制在 1600 字以内，长材料请以附件提交";return true}
  checking.value=true
  try{
    const {data}=await api.post(endpoint,{action:'office',text:prompt,id:active.value,submission:draft.value.thread.submission,selected:!!(refs.length+originals.length)},{signal})
    if(signal.aborted)return true
    if(data.route==='capability'){
      checking.value=false
      revision.value++
      await openChat(data.id)
      return true
    }
    if(['analysis','chat'].includes(data.route)){
      if(cited.value.length)throw Error('引用用于生成或修改文件。需要分析内容时，请取消引用后点击“追问”。')
      return false
    }
    if(data.route==='clarify')throw Error('请明确处理要求和目标文件格式。')
    if(data.id){remember(data.id);revision.value++}
    if(refs.length+originals.length>5)throw Error('请将本轮材料缩减至 5 份以内。')
    if(tray.value?.references.some(f=>f.parts)||boundRefs.value.some(f=>refs.includes(f.id)&&f.parts))throw Error('文件生成按整份材料处理，请恢复全部范围或单独上传节选。')
    for(const item of originals){
      preparing.value='读取附件 · '+item.file.name
      if(!/\.(xlsx|csv|docx|pdf|pptx)$/i.test(item.file.name)){refs.push(item.id!);continue}
      const opts={signal,timeout:50000,params:{conversation_id:active.value,submission_id:item.sid},
        headers:{'Content-Type':'application/octet-stream','X-File-Name':encodeURIComponent(item.file.name)}}
      let job:Job=(await api.post(base+'/originals',item.file,opts)).data
      if(signal.aborted)return true

      while(running(job)){
        await new Promise(resolve=>setTimeout(resolve,600))
        if(signal.aborted)return true
        job=await details(job.id,signal)
        if(signal.aborted)return true
      }
      if(job.status!=='succeeded')throw Error(problem(job.error))
      appendJob(job)
      refs.push(job.files[0].id)
    }
    preparing.value='提交办公需求…'
    const {data:job}=await api.post(base+'/requests',{workspace:true,text:prompt,conversation_id:active.value,inputs:refs,submission_id:draft.value.thread.submission},{signal})
    if(signal.aborted)return true
    if(job.route)throw Error(job.question||'请明确文件处理要求。')
    appendJob(job)
    input.value=''
    tray.value?.clear()
    cited.value=[]
    manual.value=null
    revision.value++
    drawer.value=false
    returnToBottom()
  }catch(e){
    if(!signal.aborted)error.value=e instanceof Error&&!('status' in e)?e.message:requestProblem(e)
  }finally{if(!signal.aborted){checking.value=false;preparing.value=''}}
  return true
}

const choice = computed(()=>chooseHistory(bound.value,input.value,tray.value?.references.length ?? 0,tray.value?.pictureCount ?? 0,manual.value))
const selected = computed({get:()=>choice.value.ids,set:(ids:string[])=>{manual.value=ids}})
const imageCount = computed(()=>(tray.value?.pictureCount ?? 0)+bound.value.filter(f=>isPicture(f)&&chosen(f)).length)
const selectionError = computed(()=> choice.value.error || (imageCount.value>(tray.value?.imageLimit ?? 5) ? '本轮图片超过模型限制，请调整参考图片' : ''))
function chosen(f: Bound) {
  return selected.value.includes(f.id)
}
const boundRefs = computed(() =>
  bound.value.filter(chosen).map((f) => ({
    id: f.id,
    ...(f.selected?.length && f.selected.length < f.parts.length ? { parts: f.selected } : {}),
  })),
)

const draft = computed(() => {
  const messages = [{ role: 'user', content: input.value.trim() }]
  const files = [...(tray.value?.references ?? []), ...boundRefs.value]
  return {
    thread: { submission: submissionId(), ...(active.value ? { id: active.value } : {}) },
    model: model.value?.model_id,
    messages,
    stream: true,
    temperature: options.temperature,
    top_p: options.top_p,
    ...(options.max_tokens === model.value?.max_output_tokens ? {} : { max_tokens: options.max_tokens }),
    ...(files?.length ? { attachments: files } : {}),
    chat_template_kwargs: { enable_thinking: thinking.value },
  }
})
const planned = shallowRef<Analysis>()
// An explicit max_tokens above the remaining context is rejected by the API.
const briefBudget = ref<number>()
const confirm = ref(false)
let plannedAt = 0
const checking = ref(false),
  budget = ref('')
watch(draft, () => {
  confirm.value = false
  planned.value = undefined
  briefBudget.value = undefined
  budget.value = ''
  error.value = ''
})
async function checkBudget() {
  if(selectionError.value){error.value=selectionError.value; drawer.value=true; return}
  const body = draft.value
  checking.value = true
  try {
    const { wire, omitted } = body.attachments
      ? fitHistory(body, model.value!.max_body_bytes)
      : { wire: { ...body, max_tokens: undefined }, omitted: 0 }
    const { data } = await api.post('/playground/context', wire, { signal: life.signal, timeout: 36000 })
    if (body !== draft.value) return
    if (!body.attachments && !automatic.value) {
      if (!Number.isSafeInteger(data.max_tokens) || data.max_tokens <= 0) throw Error()
      briefBudget.value = Math.min(data.max_tokens, options.max_tokens)
    }
    if (data.analysis_id) data.history_omitted += omitted
    planned.value = data.analysis_id ? data : undefined
    plannedAt = Date.now()
    if (data.requests > 1) {
      budget.value = '需分 ' + (data.requests - 1) + ' 批分析并汇总，共 ' + data.requests + ' 次调用'
    } else {
      budget.value = data.prompt_tokens >= data.context * 0.9
        ? '接近上下文上限，建议精简内容或缩小附件范围。'
        : '已检查，可发送。'
    }
  } catch (e) {
    if (body === draft.value) {
      const ex = e as Error & { status?: number }
      error.value = explain(ex.status || 0, ex.message)
    }
  } finally {
    checking.value = false
  }
}
async function send(approved = false) {
  const m = model.value,
    prompt = input.value.trim()
  if (!prompt || busy.value || !m || !tray.value?.ready || checking.value) return
  if (opening.value || reading.value || retrying.value) return
  if(await office(prompt))return
  if(selectionError.value){error.value=selectionError.value; drawer.value=true; return}
  if (draft.value.attachments && draft.value.attachments.length > 5) {
    drawer.value = true
    error.value = '每次最多分析 5 个附件，请取消部分历史附件的勾选'
    return
  }
  if (!valid(options, m)) {
    error.value = '回答设置超出可用范围，请刷新后重试'
    return
  }
  const original = draft.value
  const { messages } = original
  if (original.attachments?.length) {
    if (!planned.value || Date.now() - plannedAt > planned.value.seconds * 1000 - 5000) {
      planned.value = undefined
      await checkBudget()
      approved = false
      if (original !== draft.value || !planned.value) return
    }
    if (planned.value.requests > 1 && !approved) {
      confirm.value = true
      return
    }
  }
  if (!original.attachments && !automatic.value && !briefBudget.value) {
    await checkBudget()
    if (original !== draft.value || !briefBudget.value) return
  }
  const plan = planned.value
  const calls = plan?.requests ?? 1
  const body = JSON.stringify(briefBudget.value && !automatic.value && !original.attachments
    ? { ...original, max_tokens: briefBudget.value } : original)
  const bytes = (s: string) => new TextEncoder().encode(s).length
  if (
    (!plan && bytes(body) > m.max_body_bytes) ||
    (!plan && messages.reduce((n, msg) => n + bytes(msg.content), 0) > m.max_input_bytes)
  ) {
    error.value = explain(413)
    return
  }
  error.value = ''

  busy.value = true
  follow.value = true
  const ctrl = (request = new AbortController()),
    signal = life.signal
  const turn = reactive<Turn>({
    prompt,
    coverage: plan ? describe(plan) : tray.value.coverage,
    plan,
    prior: 0,
    done: 0,
    content: '',
    reasoning: '',
    html: '',
    busy: true,
    complete: false,
    note: '',
  })
  let registered = false
  scroll()
  let content = '',
    reason = '',
    timer = 0,
    timedOut = false
  const flush = () => {
    timer = 0
    turn.reasoning = reason
    if (turn.content !== content) {
      turn.content = content
      turn.html = render(content)
    }
    scroll()
  }
  const timeout = setTimeout(
    () => {
      timedOut = true
      ctrl.abort()
    },
    ((calls > 1 && plan ? plan.seconds : m.timeout_seconds) + 10) * 1000,
  )
  try {
    for (let step = 0; step < calls; step++) {
      const final = step === calls - 1
      turn.rid = undefined
      if (calls > 1)
        turn.progress = final ? '正在汇总文档内容…' : '正在分段分析 · ' + (step + 1) + ' / ' + (calls - 1)
      const response = await fetch('/api/v1/playground/chat/completions', {
        method: 'POST',
        headers: streamHeaders(),
        body: plan
          ? JSON.stringify({ model: m.model_id, analysis_id: plan.analysis_id, step, confirmed: calls > 1 })
          : body,
        signal: ctrl.signal,
        credentials: 'same-origin',
        redirect: 'error',
        cache: 'no-store',
      })
      const id = response.headers.get('x-request-id')
      if (id && /^[0-9a-f-]{36}$/i.test(id)) turn.rid = id
      if (!response.ok) {
        const data = await response.json().catch(() => null)
        turn.note = explain(response.status, data?.error?.code)
        if (response.status === 401) window.dispatchEvent(new Event('session-expired'))
        return
      }
      if (step === 0) {
        const id = response.headers.get('x-conversation-id')
        if (!id) throw Error()
        if (signal.aborted) return
        registered = true
        remember(id)
        input.value = ''
        const keys = response.headers.get('x-bound-files')?.split(',') ?? []
        const added = tray.value?.bind(keys) ?? []
        bound.value.push(...added)
        manual.value=null
        turn.files = added
        turn.omitted = Number(response.headers.get('x-history-omitted'))
        turn.created = new Date().toISOString()
        drawer.value = false
        turns.value.push(turn)
        revision.value++
        scroll()
      }
      if (!response.body || !response.headers.get('content-type')?.startsWith('text/event-stream'))
        throw Error()
      const result = await consume(response.body, (delta) => {
        if (!final) return
        reason += delta.reasoning ?? delta.reasoning_content ?? ''
        content += delta.content ?? ''
        if (!timer) timer = window.setTimeout(flush, 85)
      })
      if (!final) {
        if (!turn.rid || result.finish !== 'stop' || ctrl.signal.aborted) throw Error()
        const receipt = (await api.get('/me/requests/' + turn.rid, { signal: ctrl.signal })).data
        if (
          receipt.status !== 'succeeded' ||
          receipt.total_tokens == null ||
          receipt.token_source === 'unknown'
        )
          throw Error()
        turn.prior += receipt.total_tokens
        turn.done++
        continue
      }
      turn.total = result.total
      if (ctrl.signal.aborted) throw Error()
      if (result.finish === 'length') turn.note = '已达到输出上限，回答未完成'
      else if (!content.trim()) turn.note = '未获得正式回答'
      else turn.complete = true
    }
  } catch {
    turn.note = timedOut
      ? explain(504)
      : ctrl.signal.aborted
        ? '已停止，回答未完成'
        : calls > 1
          ? '分段分析未完成，可能遇到截断、用量未知或连接中断。请在个人用量核对已处理批次。'
          : '连接中断，回答未完成。请检查网络或稍后再试'
  } finally {
    clearTimeout(timeout)
    clearTimeout(timer)
    if (!signal.aborted) {
      if (!registered) {
        planned.value = undefined
        confirm.value = false
        turns.value.push(turn)
      }
      flush()
      turn.busy = false
      busy.value = false
      request = undefined
      void settle(turn, signal)
    }
  }
}

const modelTitle = computed(() => model.value ? modelName(model.value.model_id) : '对话模型')
const choices = computed(() => lengths(model.value?.max_output_tokens ?? 0))
function setLength(size: number) {
  if (!locked.value && choices.value.some(item => item.size === size)) options.max_tokens = size
}
// A hint only. The server always measures the full template, including history.
const showCheck = computed(() => {
  const m = model.value
  if (!m || !input.value.trim()) return false
  return draft.value.attachments?.length || input.value.length >= m.max_context_tokens / 2 ||
    new TextEncoder().encode(input.value).length >= m.max_input_bytes / 2
})
defineExpose({ active, revision, locked, modelTitle, fresh, openChat, removed })
</script>
<template>
  <div class="chat-shell">
    <section
      class="chat-room" :class="{ empty: !turns.length }" @keydown.esc="drawer=false"
      @dragover.prevent
      @drop.prevent="tray?.add($event.dataTransfer?.files ?? null)"
    >
      <div class="bound-area" v-if="bound.length">
        <button class="pick-bound" @click="drawer = !drawer" :aria-expanded="drawer">
          <el-icon><Document /></el-icon> 对话附件 · 已选 {{ selected.length }} / {{ bound.length }}　{{
            drawer ? '收起' : '选择资料'
          }}
        </button>
        <span v-if="imageCount" class="notice">本轮图片 {{ imageCount }} / {{ tray?.imageLimit }} · {{ manual ? '手动选择' : '按问题引用' }}</span>
        <button v-if="manual" :disabled="locked" @click="manual=null">恢复自动选择</button>
        <span v-if="bound.some((x) => !x.available)" class="notice">部分附件不可用，请重新上传</span>
        <div v-if="drawer" class="bound-list">
          <label v-for="f in bound" :key="f.id"
            ><input type="checkbox" :value="f.id" v-model="selected" :disabled="locked || !f.available" />{{
              f.name
            }}
            <span v-if="isPicture(f)"> · 历史图 {{ bound.filter(isPicture).indexOf(f)+1 }}</span>
            · {{ f.available ? f.parts.length + ' 段' : '不可用'
            }}<span v-if="f.selected && f.selected.length < f.parts.length"
              >（限定 {{ f.selected.length }} 段）</span
            >
            <button
              v-if="f.available && f.selected && f.selected.length < f.parts.length"
              :disabled="locked"
              @click.prevent="f.selected = undefined"
            >
              恢复全选
            </button>
          </label>
        </div>
      </div>
      <div class="feed" ref="feed" @scroll="track">
        <div class="welcome" v-if="!turns.length">
          <Mark />
          <template v-if="tray?.references.length">
            <h1>想了解附件中的哪些内容？</h1>
            <p>可以提取要点、比较差异，或指定要分析的范围。</p>
          </template>
          <template v-else>
            <h1>今天想完成什么？</h1>
            <p>上传文档或图片，或直接输入你的问题</p>
          </template>
          <div class="starters" v-if="!tray?.references.length">
            <button v-for="p in prompts" :key="p.name" :disabled="!model" @click="choose(p.text)">
              <el-icon><component :is="p.icon" /></el-icon>{{ p.name }}
            </button>
          </div>
        </div>
        <div class="thread" v-else>
          <article v-for="(t, i) in turns" :key="t.job?.id ?? i">
            <div class="stamp" v-if="t.created">{{ stamp(t.created) }}</div>
            <div class="question">
              <div class="sent-file office-source" v-for="item in t.job?.plan?.inputs" :key="item.id">
                <el-icon><Document/></el-icon>
                <a v-if="sources.has(item.id)" :href="sources.get(item.id)!.file.download" download>{{item.name}}</a>
                <span v-else>{{item.name}}{{item.kind==='result'?' · 引用 v'+item.version:item.kind==='original'?' · 原件已删除':''}}</span>
                <el-dropdown v-if="sources.has(item.id)" trigger="click">
                  <button class="source-action" :disabled="locked" aria-label="原件操作">原件 <el-icon><ArrowDown/></el-icon></button>
                  <template #dropdown><el-dropdown-menu>
                    <el-dropdown-item :disabled="locked" @click="selectOutput(sources.get(item.id)!.file)">{{cited.some(f=>f.id===item.id)?'取消引用':'引用原件'}}</el-dropdown-item>
                    <el-dropdown-item :disabled="locked" @click="askAbout(sources.get(item.id)!.file)">追问原件内容</el-dropdown-item>
                    <el-dropdown-item :disabled="locked" @click="dropSource(item.id)">删除原件</el-dropdown-item>
                  </el-dropdown-menu></template>
                </el-dropdown>
              </div>
              <div class="sent-file" v-for="f in t.files" :key="f.id">
                <PrivateImage v-if="active && /\.(png|jpe?g|webp)$/i.test(f.name)" :key="f.id" :conversation="active" :file="f.id" />
                <el-icon v-else><Document /></el-icon>{{ f.name }} · {{ Math.ceil(f.size / 1024) }} KB
              </div>
              <small v-if="t.omitted && !t.plan" class="sources">本轮未带入 {{ t.omitted }} 轮历史问答</small>
              <small v-if="t.coverage" class="sources">{{ t.coverage }}</small
              >{{ t.prompt }}
            </div>
            <div class="bot"><Mark />华芯 AI <small v-if="mock">Mock 示例</small></div>
            <OfficeCard v-if="t.job" @resize="scroll" :job="t.job" :selected="cited.map(f=>f.id)" :locked="locked" @select="selectOutput" @read="askAbout" :retried="submissions.has(retryKey(t.job.id))" @edit="editJob(t.job)" @retry="regenerate(t.job)" @removed="cited=[];turns.splice(i,1)"/>
            <template v-else>
            <details class="evidence" v-if="t.plan">
              <summary>{{ t.complete ? '本次分析范围' : '计划分析范围' }} · 查看位置</summary>
              <div v-for="(file, index) in t.plan.coverage" :key="index">
                <b>{{ file.name }}</b
                >　{{ file.labels.join('、') }}
              </div>
            </details>
            <details v-if="t.reasoning" class="thought">
              <summary>思考过程</summary>
              <p>{{ t.reasoning }}</p>
            </details>
            <div class="answer" @click="snippet" v-html="t.html"></div>
            <p v-if="t.busy" class="hint composing" role="status">
              {{ t.content ? '生成中…' : t.reasoning ? '思考中…' : t.progress || '等待响应…' }}
            </p>
            <p class="notice" v-if="t.note">
              {{ t.note }}
              <el-button link type="primary" :disabled="busy" @click="choose(t.prompt)">重新编辑</el-button>
              <small>再次发送可能产生额外用量</small>
            </p>
            <div class="bill" v-if="!t.busy">
              <el-button v-if="t.content" link :icon="CopyDocument" @click="copyText(t.content)"
                >复制回答</el-button
              >
              <span v-if="t.done">{{ t.done }} 批摘要 · {{ num(t.prior) }} Token，末次调用</span>
              <b v-if="t.done && t.bill?.total_tokens != null && t.bill.token_source !== 'unknown'"
                >合计 {{ num(t.prior + t.bill.total_tokens) }} Token</b
              >
              <template v-if="t.bill">
                <span
                  >{{ title(t.bill.status) }} ·
                  {{
                    t.bill.status === 'rejected'
                      ? '不计消耗'
                      : usageLabel(environment, t.bill.token_source, t.bill.total_tokens) +
                        (t.bill.total_tokens == null || t.bill.token_source === 'unknown'
                          ? ''
                          : ' ' + num(t.bill.total_tokens) + ' Token')
                  }}
                  · {{ num(t.bill.latency_ms, ' ms') }}</span
                >
              </template>
              <template v-else-if="t.rid"
                ><span
                  >{{
                    t.total != null ? (mock ? '模拟用量 ' : '流末用量 ') + t.total + ' · ' : ''
                  }}结算中</span
                ><el-button v-if="!t.pending" link @click="settle(t, life.signal)"
                  >刷新结算</el-button
                ></template
              >
              <span v-else>未取得请求编号，请在个人用量中核对</span>
            </div>
          </template></article>
        </div>
      </div>
      <div class="dock">
        <button class="jump" v-if="!follow && turns.length" type="button" aria-label="返回底部" @click="returnToBottom"><el-icon><ArrowDown/></el-icon></button>
        <small class="preparing" v-if="retrying" role="status">正在重新提交…</small>
        <small class="preparing" v-if="preparing" role="status">{{preparing}}</small>
        <details v-if="unused.length&&!preparing" class="uncited"><summary>未关联的原件 · {{unused.length}}</summary>
          <div class="sent-file office-source" v-for="{file} in unused" :key="file.id">
            <a :href="file.download" download>{{file.name}}</a>
            <button class="source-action" :disabled="locked" @click="selectOutput(file)">引用</button>
            <button class="source-action" :disabled="locked" @click="dropSource(file.id)">删除</button>
          </div>
        </details>
        <small v-if="reading" role="status">正在读取历史文件…</small>
        <p class="notice" v-if="error" role="alert">{{ error }}</p>
        <div class="confirm" v-if="confirm && planned" role="alert">
          <b>分批处理所选资料</b>
          <p>
            {{ planned.requests - 1 }} 批摘要和 1 次汇总，最多 {{ num(planned.token_ceiling) }} Token，限时
            {{ planned.seconds }} 秒。各批独立计量，中途停止也会产生用量。
          </p>
          <el-button @click="confirm = false">调整范围</el-button>
          <el-button type="primary" :disabled="checking" @click="send(true)">确认分析</el-button>
        </div>
        <form @submit.prevent="send()" class="composer">
          <div v-if="cited.length" class="refs"><button type="button" v-for="f in cited" :key="f.id" :disabled="locked" @click="selectOutput(f)">引用 {{f.name}} ×</button></div>
          <FileTray ref="tray" :busy="locked" />
          <textarea
            @paste="tray?.paste($event)"
            ref="box"
            autocomplete="off"
            spellcheck="false"
            aria-label="消息"
            :disabled="!model || locked"
            rows="2"
            :placeholder="ready ? '输入消息或粘贴截图，Shift + Enter 换行' : '正在获取授权…'"
            v-model="input"
            @keydown.enter="enter"
          ></textarea>
          <div class="controls">
            <button
              type="button"
              title="添加附件，支持文档和图片"
              aria-label="添加附件"
              :disabled="!model || busy"
              @click="tray?.pick()"
            >
              <el-icon><Plus /></el-icon>
            </button>
            <button
              type="button"
              :aria-pressed="thinking" aria-label="深度思考"
              :disabled="!model?.thinking_supported || busy"
              @click="thinking = !thinking"
            >
              <el-icon v-if="thinking"><Check /></el-icon>
              {{ model && !model.thinking_supported ? '不支持深度思考' : '深度思考' }}
            </button>
            <el-dropdown placement="top-start" trigger="click" :disabled="locked || !model || choices.length < 2"
              @command="setLength">
              <button type="button" class="length" aria-label="回答长度" :disabled="locked || !model || choices.length < 2"
                :title="automatic ? '根据剩余上下文自动分配回答长度' : '简洁回答，复杂内容可能提前结束'">
                {{ automatic ? '自动' : '简洁' }}<el-icon v-if="choices.length > 1"><ArrowDown /></el-icon>
              </button>
              <template #dropdown>
                <el-dropdown-menu class="length-menu">
                  <el-dropdown-item v-for="option in choices" :key="option.size" :command="option.size">
                    {{ option.label }}<el-icon v-if="option.size === options.max_tokens"><Check /></el-icon>
                  </el-dropdown-item>
                </el-dropdown-menu>
              </template>
            </el-dropdown>
            <button v-if="busy" type="button" class="send" @click="stop">停止生成</button>
            <button
              v-else
              type="submit"
              aria-label="发送"
              class="send"
              :disabled="!model || locked || !input.trim() || !tray?.ready"
            >
              <el-icon><ArrowUp /></el-icon>
            </button>
          </div>
          <div class="budget" v-if="!busy && showCheck">
            <span role="status">{{ budget }}</span>
            <button type="button" @click="checkBudget" :disabled="!input.trim() || !tray?.ready || checking">
              {{ checking ? (draft.attachments ? '正在定位相关内容…' : '计算中…') : '检查上下文' }}
            </button>
          </div>
        </form>
        <small
          ><template v-if="mock">Mock 固定示例 · </template
          >{{deploymentNotice(model?.deployment)}}</small
        >

      </div>
    </section>
  </div>
</template>
<style scoped>
.refs{display:flex;gap:5px;overflow:auto}.refs button{border:0;background:var(--tint);color:var(--blue);white-space:nowrap;padding:5px;border-radius:6px}
.chat-shell {
  display: flex;
  position: relative;
  height: calc(100dvh - 60px);
  overflow: hidden;
}
.chat-room {
  flex: 1;
  min-width: 0;
}
.sent-file,
.pick-bound {
  display: flex;
  align-items: center;
  gap: 6px;
}
.stamp {
  text-align: right;
  font-size: 11px;
  color: var(--muted);
  margin-bottom: 6px;
}
.sent-file {
  background: var(--surface);
  padding: 6px 10px;
  border-radius: 8px;
  color: var(--body);
  font-size: 13px;
  margin-bottom: 6px;
  white-space: normal;
}
.bound-area {
  margin: 0 auto;
  width: min(820px, 94%);
  font-size: 13px;
  border-bottom: 1px solid var(--line);
  padding-bottom: 7px;
}
.bound-area button {
  cursor: pointer;
  background: transparent;
  border: 0;
  font-size: 13px;
  color: var(--blue);
}
.bound-list {
  max-height: 125px;
  overflow: auto;
  display: grid;
  gap: 6px;
  padding: 10px 4px;
  overflow-wrap: anywhere;
}
.chat-room {
  height: calc(100dvh - 60px);
  display: flex;
  flex-direction: column;
  background: var(--surface);
  color: var(--ink);
}
.controls,
.bot,
.bill,
.starters,
.starters button,
.controls button {
  display: flex;
  align-items: center;
  gap: 10px;
}
.feed {
  flex: 1;
  overflow: auto;
  display: flex;
  flex-direction: column;
  overscroll-behavior: contain;
  overflow-anchor: none;
}
.welcome {
  text-align: center;
  margin: auto;
  padding: 32px 16px;
}

h1 {
  font-size: clamp(24px, 3vw, 34px);
  margin: 14px 0 10px;
}
.welcome p,
.bill,
.controls button {
  color: var(--muted);
}
.starters {
  justify-content: center;
  margin: 28px auto;
  flex-wrap: wrap;
}
.starters button,
.controls button {
  border: 1px solid var(--line);
  background: var(--surface);
  padding: 10px 16px;
  border-radius: 10px;
  color: var(--body);
}
.starters button:hover,
.controls button[aria-pressed='true'],
.controls button[aria-expanded='true'] {
  border-color: #8caffc;
  color: var(--blue);
  background: var(--canvas);
}
.starters .el-icon {
  color: var(--blue);
  font-size: 19px;
}
.thread,
.dock {
  width: min(820px, 94%);
  margin: 0 auto;
}
.dock {
  padding: 12px 0 18px;
  text-align: center;
}
.dock > small {
  display: block;
  margin-top: 12px;
}
.composer {
  padding: 16px 18px;
  border: 1px solid #cedbef;
  border-radius: 18px;
  box-shadow: 0 7px 32px #274f9111;
  background: var(--surface);
}
.composer:focus-within {
  border-color: #729df8;
}
textarea {
  display: block;
  resize: none;
  width: 100%;
  outline: none;
  border: none;
  font: inherit;
  font-size: 16px;
  line-height: 1.65;
  color: var(--ink);
}
.confirm,
.evidence {
  border-radius: 12px;
  background: var(--canvas);
  padding: 10px 14px;
  color: var(--body);
  font-size: 13px;
  margin: 6px 0 14px;
  line-height: 1.6;
}
.confirm p {
  margin: 4px 0 8px;
}
.evidence {
  max-height: 150px;
  overflow: auto;
  overflow-wrap: anywhere;
}
.evidence summary {
  cursor: pointer;
}
.sources {
  display: block;
  color: var(--body);
  font-size: 12px;
  margin-bottom: 3px;
}
.budget {
  display: flex;
  gap: 4px;
  align-items: center;
  flex-wrap: wrap;
  font-size: 12px;
  color: var(--muted);
  margin-top: 9px;
  text-align: left;
}
.budget button {
  background: none;
  border: 0;
  color: var(--blue);
  cursor: pointer;
  font: inherit;
}
.controls {
  flex-wrap: wrap;
  margin-top: 10px;
}
.controls button {
  font-size: 13px;
  padding: 7px 11px;
  border-radius: 18px;
  gap: 6px;
}

.controls .send {
  margin-left: auto;
  font-size: 14px;
  background: var(--blue);
  color: white;
  border: none;
  min-height: 36px;
  min-width: 36px;
  justify-content: center;
}
.send .el-icon {
  font-size: 19px;
}
button:disabled {
  opacity: 0.55;
  cursor: default;
}
article {
  margin: 14px 0 26px;
  overflow-wrap: anywhere;
}
.question {
  background: var(--tint);
  width: fit-content;
  max-width: 87%;
  margin: 0 0 22px auto;
  padding: 10px 16px;
  border-radius: 14px 14px 3px 14px;
  white-space: pre-wrap;
  line-height: 1.7;
  font-size: 15px;
}
.bot {
  font-weight: 600;
  margin: 10px 0;
}
.bot :deep(svg) {
  width: 26px;
  height: 26px;
}
.thought {
  border: none;
  margin: 10px 0;
  padding: 8px 14px;
  background: var(--canvas);
  font-size: 14px;
  border-radius: 8px;
}
.thought p {
  white-space: pre-wrap;
}
.answer {
  font-size: 15px;
  line-height: 1.8;
  overflow-x: auto;
}
.answer :deep(p),
.answer :deep(h3) {
  margin: 8px 0;
}
.answer :deep(table) {
  border-collapse: collapse;
  width: 100%;
  text-align: left;
}
.answer :deep(td),
.answer :deep(th) {
  border: 1px solid var(--line);
  padding: 6px 12px;
}
.answer :deep(th) {
  background: var(--canvas);
}
.answer :deep(.snippet) {
  background: var(--canvas);
  font-size: 14px;
  border-radius: 9px;
  overflow: hidden;
}
.answer :deep(.snippet > div) {
  background: var(--canvas);
  color: var(--body);
  padding: 5px 14px;
  display: flex;
  justify-content: space-between;
  font-size: 13px;
}
.answer :deep(button) {
  border: none;
  background: none;
  color: var(--blue);
}
.answer :deep(pre) {
  padding: 0 16px;
  overflow: auto;
}
.notice {
  color: var(--warn);
  margin: 9px 0;
  line-height: 1.7;
}
.bill {
  font-size: 12px;
  flex-wrap: wrap;
  margin-top: 10px;
}
@media (max-width: 600px) {
  .composer {
    padding: 10px;
  }
  .controls {
    gap: 5px;
  }
  .controls button {
    padding: 7px 9px;
  }
  .dock > small {
    font-size: 11px;
  }
  .starters {
    margin-top: 16px;
  }
  .starters button {
    padding: 9px;
  }
  .dock {
    padding-bottom: 10px;
  }
  .welcome {
    padding: 12px;
  }
  .thread {
    padding: 0 4px;
  }
}

.chat-room {background:var(--surface);min-height:0;position:relative}

.chat-room.empty .feed {flex:1 1 auto;min-height:0}
.empty .welcome{margin:auto auto 0;padding:24px 10px 0}
.empty .welcome h1{font-size:clamp(24px,2.2vw,34px);margin:17px 0 9px;letter-spacing:-.7px}
.empty .welcome .himc{width:49px;height:66px}
.empty .starters{margin:27px auto 15px;gap:10px}
.starters button{padding:10px 15px;border-radius:24px;font-size:13px;background:var(--surface);color:var(--ink);transition:transform .15s}
.starters button:hover{transform:translateY(-2px)}
.starters button:nth-child(2) i{color:#079987}
.starters button:nth-child(3) i{color:#8860d3}
.starters button:nth-child(4) i{color:#bc731c}
.empty:after{content:"";flex:1 1 0}
.empty:has(.confirm):after{display:none}
.dock{position:relative;flex:none}
.jump{display:grid;place-items:center;width:36px;height:36px;border-radius:50%;border:1px solid var(--line);color:var(--ink);background:var(--surface);position:absolute;left:50%;top:-32px;transform:translateX(-50%);box-shadow:var(--lift);z-index:2}
.thread,.dock{width:min(790px,93%)}
.dock>small{color:var(--muted);line-height:1.6}
.composer{background:var(--surface);border:1px solid var(--edge);box-shadow:var(--lift);border-radius:22px;padding:18px 20px 12px}
.composer:focus-within{border-color:var(--blue);box-shadow:0 0 0 3px var(--tint),var(--lift)}
textarea{background:none;field-sizing:content;min-height:58px;max-height:min(18dvh,172px);line-height:1.65}
textarea::placeholder{color:var(--muted);font-size:15px}
.controls{gap:7px}
.controls button:not(.send){background:var(--canvas);border-color:transparent;color:var(--body);height:34px}
.controls button:is([aria-expanded=true],[aria-pressed=true]){background:var(--tint);color:var(--blue)}
.controls .el-icon{font-size:17px}
.controls .send{min-width:39px;min-height:39px;border-radius:24px;background:var(--action)}
.controls .send .el-icon{font-size:21px}
.budget{justify-content:space-between;border-top:1px solid var(--line);padding-top:9px}
.budget button:disabled{color:var(--muted);opacity:.88}
.office-source{display:flex;align-items:center;gap:7px;max-width:100%;white-space:normal}
.office-source a,.office-source>span{overflow-wrap:anywhere;min-width:0;flex:1;text-decoration:none;color:var(--body)}
.office-source a:hover{color:var(--blue);text-decoration:underline}
.source-action{border:0;background:none;padding:4px;color:var(--blue);font-size:12px;cursor:pointer;white-space:nowrap}
.uncited{max-height:110px;overflow:auto;color:var(--muted);font-size:13px}
.preparing{overflow-wrap:anywhere;font-size:13px;color:var(--blue)}
.refs button{overflow-wrap:anywhere;max-width:100%}
.bot .himc{width:24px;height:32px}
.answer{font-size:16px;line-height:1.86}
.answer :deep(:is(h1,h2,h3)){font-size:1.14em;margin:1em 0 .45em}
.answer :deep(blockquote){margin:12px 0;border-left:3px solid var(--blue);padding:4px 16px;background:var(--canvas);color:var(--body)}
.answer :deep(:is(ul,ol)){padding-left:1.5em}
.answer :deep(.katex-display){overflow:auto;padding:4px}
.answer :deep(th){white-space:nowrap}
.answer :deep(.snippet){margin:16px 0;background:#101f38;color:#edf4ff;border-radius:12px}
.answer :deep(.snippet>div){padding:7px 14px;background:#213554;color:#c3d2e8}
.answer :deep(.snippet button){color:#91caff}
.question{background:var(--tint);border-radius:18px 18px 4px 18px;padding:13px 18px}
.bill{margin-top:16px}
.composing:before{content:'';display:inline-block;width:8px;height:8px;background:var(--blue);border-radius:50%;margin-right:8px;animation:pulse 1s ease-in-out infinite alternate}
@keyframes pulse{to{opacity:.22}}
.bound-area{max-height:22dvh;overflow:auto}
.confirm,.dock>.notice{max-height:16dvh;overflow:auto}
@media(max-width:610px){
 .empty .starters{max-width:310px;gap:8px;margin:20px auto 8px}
 .empty .welcome{padding:12px 0 0}
 .empty .welcome .himc{width:38px;height:52px}
 .composer{padding:12px 10px 8px;border-radius:17px}
 .controls{gap:3px}
 .controls button:not(.send){padding:6px 8px}
 .controls .send{min-width:35px;min-height:35px}
 .budget{font-size:11px}
 .budget button{padding:1px}
 
}
@media(max-height:710px){.empty:after{display:none}.empty .welcome{margin:auto}.empty .welcome .himc{display:none}.dock>small{margin-top:4px}.dock{padding:5px 0}}
.controls button[aria-label="添加附件"]{padding:0;width:34px;justify-content:center}
.controls button[aria-label="添加附件"] .el-icon{font-size:20px}
.controls .length .el-icon{font-size:12px}
.length-menu :deep(.el-dropdown-menu__item){justify-content:space-between;min-width:102px;gap:12px}
.length-menu :deep(.el-icon){color:var(--blue);margin-right:0}
.controls button:not(:disabled):not(.send):hover{background:var(--tint);color:var(--blue)}
.bound-area{padding-top:10px;width:min(820px,93%)}
.thread,.dock{width:min(820px,93%)}
.thread{padding-top:12px}

@media(max-width:440px){.controls button:not(.send){padding:6px;gap:3px}.controls .send{padding:6px}}
</style>
