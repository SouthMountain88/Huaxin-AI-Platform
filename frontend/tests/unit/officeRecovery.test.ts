import { expect, test } from 'vitest'
import { problem, requestProblem, retryBody, type Job } from '../../src/office'

const job:Job={
  id:'cf005836-57ec-4473-b67a-50be169f3a59',
  submission_id:'386348b1-b969-413d-83d2-53545c1c303c',
  conversation_id:'f0914550-b032-45bb-bebf-b8511d465541',
  tool:'office.compose',
  status:'failed',
  instruction:'根据附件制作 4 页培训 PPT',
  error:'invalid_slide_plan',
  plan:{
    intent:'rebuild',
    inputs:[
      {kind:'original',name:'资料.pdf',id:'first'},
      {kind:'result',name:'历史材料.docx',id:'second',version:2},
    ],
  },
  progress:30,created_at:'',files:[],request_ids:[],
}

test('重新生成复用原输入顺序与指令，使用新的稳定提交标识，不复制模型参数',()=>{
  const first=retryBody(job,job.conversation_id)!
  expect(first).toEqual({
    workspace:true,text:job.instruction,inputs:['first','second'],
    conversation_id:job.conversation_id,submission_id:'cf005836-57ec-8473-b67a-50be169f3a59',
  })
  expect(first.submission_id).not.toBe(job.submission_id)
  expect(retryBody({...job},job.conversation_id)).toEqual(first)
  expect(retryBody({...job,id:job.submission_id},job.conversation_id)?.submission_id).not.toBe(first.submission_id)
})

test('跨会话、非失败或无原任务信息时不发起重试',()=>{
  expect(retryBody(job,'other')).toBeUndefined()
  for(const status of ['queued','running','succeeded','cancelled']){
    expect(retryBody({...job,status},job.conversation_id)).toBeUndefined()
  }
  expect(retryBody({...job,plan:undefined},job.conversation_id)).toBeUndefined()
  expect(retryBody({...job,instruction:''},job.conversation_id)).toBeUndefined()
})

test('办公错误展示区分失败原因与操作，不泄露原始技术信息',()=>{
  for(const [code,text] of Object.entries({
    invalid_slide_plan:'幻灯片规划',
    invalid_slide_content:'内容未通过校验',
    slide_page_count:'封面计入总页数',
    invalid_original:'解析失败',
    narrow_scope:'材料范围过大',
    planner_busy:'额度不足',
    conversion_failed:'转换失败',
    quality_failed:'完整性检查',
    task_timeout:'处理超时',
    cancelled:'已取消',
  }))expect(problem(code)).toContain(text)
  expect(problem('quality_failed','提取材料内容')).toContain('解析失败')
  expect(problem('__proto__')).toEqual(problem())
  expect(requestProblem({status:503,message:'/secret/path'})).not.toContain('/secret/path')
  expect(requestProblem({status:404})).toContain('重新上传')
  expect(requestProblem({status:429})).toContain('额度不足')
})
