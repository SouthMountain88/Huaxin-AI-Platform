import { api } from './api'

export type Output = {id:string;name:string;download:string;version:number;kind:string;bytes:number}
export type Job = {
  id:string; conversation_id:string; submission_id:string; tool:string; timeline?:string[]; instruction?:string
  status:string; progress:number; error?:string; created_at:string; files:Output[]; request_ids:string[]
  receipts?:{coverage?:{source:number,start:number,end:number}[]}[]
  plan?:{intent:string;formats?:string[];steps?:string[];inputs:{name:string;id:string;kind:string;version?:number}[]}
}
export const base='/playground/office'
export const running=(job:Job)=>['queued','running'].includes(job.status)
export function deploymentNotice(scope?:string) {
  return (scope==='internal'?'内部部署模型':'非内部模型 · 请勿输入敏感信息')+' · 问答及处理后的附件保存在本人历史，可删除对话清除'
}

const readError='文件读取或解析失败。请确认文件可打开、未加密，并重新上传。'
const missing='原附件已删除、过期或不可用，请重新上传。'
const busy='服务繁忙或可用额度不足。请检查个人用量，稍后再试。'
const reasons:Record<string,string>={
  invalid_original:readError,source_unreadable:readError,corrupt_file:readError,
  file_missing:missing,source_changed:missing,expired:missing,invalid_reference:missing,
  media_mismatch:'文件类型与内容不符，请按实际格式重新导出。',
  unsupported_original:'该文件格式暂不支持，请转换为常用办公格式后再上传。',
  upload_interrupted:'上传中断，请确认网络连接后重新上传。',
  file_size:'附件大小超限，请压缩或分拆后重新上传。',
  missing_source_page:'未找到指定页面，请检查原文件页码。',
  ocr_review_required:'扫描件文字无法可靠识别，请上传文字版或更清晰的原件。',
  invalid_plan:'模型返回的内容规划不符合要求，请重新生成或简化任务。',
  invalid_slide_plan:'模型返回的幻灯片规划未通过校验，请重新生成或简化要求。',
  slide_page_count:'规划页数与要求不符，封面计入总页数。请重新生成或修改页数。',
  invalid_page_request:'请指定 4 至 16 页的总页数，含封面。',
  invalid_slide_content:'幻灯片内容未通过校验，请重新生成或核对材料和要求。',
  planner_unavailable:'暂时无法生成内容规划，请稍后重新生成。',
  planner_rejected:'规划请求未通过，请检查模型授权、用量和材料范围。',
  incomplete_plan:'模型未完整返回内容规划，请缩小材料范围后重试。',
  planner_busy:busy,busy,admission_unavailable:'服务暂不可用，请稍后再试。',
  metering_pending:'本次用量尚未结算，请稍后核对个人用量再提交。',
  conversion_failed:'文件转换失败，请确认原件可以打开，或先选择单一输出格式。',
  converter_cleanup_failed:'转换服务暂时异常，请稍后重试或联系管理员。',
  quality_failed:'文件未通过完整性检查，请核对原件或简化要求后重新提交。',
  invalid_output:'生成的文件无法交付，请减少内容或图片后重新生成。',
  worker_failure:'文件处理异常中断，请稍后再试。若问题持续，请联系管理员。',
  storage_unavailable:'文件暂时无法保存，请稍后再试。',
  history_capacity:'保存空间不足，请清理不再需要的文件。',
  storage_limit:'保存空间不足，请清理不再需要的文件。',
  office_busy:'本会话仍有文件任务，请在结束后删除。',
  newer_version:'该文件已有修订版，请先删除后续版本。',
  narrow_scope:'材料范围过大，请按章节或页码拆分后提交。',
  memory_limit:'本次材料超出处理容量，请拆分文件或减少图片。',
  scope_required:'请指定要修改的章节或精确替换的文字。',
  sheet_scope:'请核对工作表、表头、统计列和数据范围。',
  task_timeout:'处理超时，请缩小范围后再提交。',
  queue_timeout:'排队超时，请稍后重新提交。',
  office_queue_full:'办公任务排队已满，请稍后再提交。',
  obsolete_version:'请选择最新版本修改。',
  interrupted:'任务已中断，请检查后重新提交。',
  session_expired:'会话或授权已失效，请重新登录。',
  submission_conflict:'提交记录存在冲突，请刷新查看已有任务。',
  cancelled:'已取消本次处理，没有交付新文件。',
}
export function problem(code?:string, stage?:string) {
  if (code && Object.hasOwn(reasons,code)) {
    if(code==='quality_failed' && /读取附件|提取材料/.test(stage||'')) return readError
    return reasons[code]
  }
  if(code?.startsWith('sheet_')) return reasons.sheet_scope
  return '本次处理未完成。请稍后重试，若问题持续请联系管理员。'
}
export function requestProblem(e:unknown) {
  const {status,message}=e as Error & {status?:number}
  if(!status)return '连接中断，请重新联网后刷新查看任务状态。'
  if(status===404)return missing
  if(status===401||status===403)return reasons.session_expired
  if(status===429&&!Object.hasOwn(reasons,message)) return busy
  return problem(message)
}

// The backend uses UUIDv4 job IDs. Keep a stable, separate UUIDv8
// submission key per failed job across reloads, tabs and lost responses.
export const retryKey=(id:string)=>id.slice(0,14)+'8'+id.slice(15)
export function retryBody(job:Job,conversation:string) {
  if(job.status!=='failed'||job.tool!=='office.compose'||!job.instruction||!job.plan||
    !conversation||job.conversation_id!==conversation)return
  return {
    workspace:true,conversation_id:conversation,submission_id:retryKey(job.id),
    text:job.instruction,inputs:job.plan.inputs.map(f=>f.id),
  }
}
export async function details(id:string,signal:AbortSignal):Promise<Job>{
  return (await api.get(base+'/jobs/'+id,{signal,timeout:12000})).data
}
