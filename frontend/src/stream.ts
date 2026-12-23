export interface Delta {
  content?: string
  reasoning?: string
  reasoning_content?: string
}
export function explain(status: number, code?: string) {
  const documents: Record<string, string> = {
    history_capacity: '历史附件空间不足，请删除不再需要的对话或联系管理员。',
    attachment_missing: '历史附件不可用，请取消引用或重新上传。',
    attachment_unavailable: '该附件无法保存，请转成可解析的文本后重试。',
    conversation_missing: '对话已删除或不可访问，请新建对话。',
    already_sent: '这条消息已经登记，请从历史对话查看结果。',
    conversation_busy: '对话正在生成或已更新，请重新打开后继续。',
    storage_unavailable: '历史附件存储不可用，请稍后再试。',
    summary_limit: '完整分析将超过分批或总用量上限。请先选择几个章节，或改问文档概览。',
    planning_limit: '定位内容超时，请缩小分析范围后再试。',
    location_missing: '所选资料中未找到指定页码或章节，请检查位置或恢复全选。',
    evidence_too_large: '问题和必要证据无法同时放入上下文。请缩短问题、减少对比文件或选择更小范围。',
    question_too_large: '问题本身超出输入字节限制，请缩短后再试。',
    analysis_expired: '分析计划已过期或附件已移除，请检查附件后重新发送。',
    analysis_conflict: '该批次正在执行或已经完成，请查看用量，避免重复发送。',
    summary_confirmation: '需要确认分批分析的调用规模。',
    trial_limit: '本次分析所需请求数超过剩余体验次数，请选择更小范围。',
    daily_quota: '已达到今日用量配额，分析已停止。已完成批次可在个人用量中核对。',
    monthly_quota: '已达到本月用量配额，分析已停止。已完成批次可在个人用量中核对。',
  }
  if (code && documents[code]) return documents[code]
  if (code === 'select_scan_page') return '请指定一个扫描页，例如“分析第 2 页的图表”'
  if (code === 'vision_disabled') return '原生视觉不可用，请重新上传进行 OCR 文字识别'
  if (code === 'vision_context') return '图片缩放后仍超出上下文，请裁剪重点区域、减少参考图或新建对话'
  if (code === 'image_count') return '图片数量超过当前模型限制，请取消勾选历史图片或移除待发送图片'
  if (code === 'template_rejected') return '模板未接受本次输入，请减少附件或缩小图片后再试'
  if (code === 'context_limit') return '上下文不足，请缩小附件范围、减少输出或新建对话'
  if (code === 'attachment_expired') return '附件已过期或已移除，请重新上传'
  if (code === 'tokenizer_unavailable') return '无法确认模型上下文，请稍后再试'
  const messages: Record<number, string> = {
    400: '参数或上下文超出模型限制，请检查设置',
    401: '登录已失效，请重新登录',
    403: '未获模型授权或会话校验失败，请刷新页面',
    409: '账号策略已变化，请刷新页面',
    413: '输入超出字节限制，请缩小附件范围、缩短内容或新建对话',
    429: '请求过于频繁、并发已满或已达到额度，请稍后查看用量',
    502: '模型响应异常，回答未完成',
    503: '服务暂不可用，请稍后再试',
    504: '生成超时，回答未完成',
    408: '发送超时，请检查网络',
  }
  return messages[status] || '请求失败，请检查网络或稍后重试'
}

export async function consume(stream: ReadableStream<Uint8Array>, onDelta: (delta: Delta) => void) {
  const reader = stream.getReader(),
    utf8 = new TextDecoder('utf-8', { fatal: true })
  let buffer = '',
    total: number | undefined,
    finish = ''
  try {
    for (;;) {
      const { value, done } = await reader.read()
      buffer += utf8.decode(value, { stream: !done })
      let match: RegExpExecArray | null
      while ((match = /\r?\n\r?\n|\r\r/.exec(buffer))) {
        const event = buffer.slice(0, match.index)
        buffer = buffer.slice(match.index + match[0].length)
        const data = event
          .split(/\r\n|\n|\r/)
          .filter((line) => line.startsWith('data:'))
          .map((line) => line.slice(5).trimStart())
          .join('\n')
          .trim()
        if (!data) continue
        if (data === '[DONE]') {
          if (!['stop', 'length'].includes(finish)) throw Error('incomplete')
          return { total, finish }
        }
        const obj = JSON.parse(data)
        if (obj.error) throw Error('upstream')
        if (Number.isSafeInteger(obj.usage?.total_tokens) && obj.usage.total_tokens >= 0)
          total = obj.usage.total_tokens
        const first = obj.choices?.[0]
        if (first?.finish_reason) finish = first.finish_reason
        if (first?.delta) {
          const { reasoning, reasoning_content, content } = first.delta
          if ([reasoning, reasoning_content, content].some((v) => v != null && typeof v !== 'string'))
            throw Error('delta')
          onDelta(first.delta)
        }
      }
      if (done) throw Error('incomplete')
    }
  } finally {
    await reader.cancel().catch(() => {})
    reader.releaseLock()
  }
}
