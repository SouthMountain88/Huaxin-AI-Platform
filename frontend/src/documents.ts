export interface Evidence {
  name: string
  used: number
  total: number
  partial: boolean
  labels: string[]
  notes: string[]
}
export interface Analysis {
  analysis_id: string
  requests: number
  token_ceiling: number
  history_omitted: number
  strategy: 'overview' | 'search' | 'full' | 'summary'
  coverage: Evidence[]
  seconds: number
}
export function describe(plan: Analysis) {
  const mode = { overview: '文档概览', search: '定向问答', full: '所选资料', summary: '分批摘要' }[
    plan.strategy
  ]
  const lines = plan.coverage.map((source) => {
    const detail = source.partial ? '部分内容' : '全部可提取内容'
    return (
      source.name +
      ' · ' +
      source.used +
      '/' +
      source.total +
      ' 段 · ' +
      detail +
      (source.notes.length ? ' · ' + source.notes.join(' / ') : '')
    )
  })
  if (plan.history_omitted) lines.push('上下文空间有限，未带入 ' + plan.history_omitted + ' 轮问答')
  return mode + ' · ' + lines.join('；')
}

/** Bound the transport envelope before the server measures the templated input. */
export function fitHistory<T extends { messages: { role: string; content: string }[] }>(
  body: T,
  cap: number,
) {
  const size = (x: unknown) => new TextEncoder().encode(JSON.stringify(x)).length
  const last = body.messages.length - 1
  let used = size({ ...body, messages: [body.messages[last]] })
  if (used > cap) throw Object.assign(new Error('question_too_large'), { status: 413 })
  let start = last
  while (start >= 2) {
    const extra = size(body.messages[start - 1]) + size(body.messages[start - 2]) + 2
    if (used + extra > cap) break
    used += extra
    start -= 2
  }
  return { wire: { ...body, messages: body.messages.slice(start) }, omitted: start / 2 }
}
