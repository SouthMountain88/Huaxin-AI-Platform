import { it, expect } from 'vitest'
import { consume, explain, type Delta } from '../../src/stream'
import { render } from '../../src/render'

function packets(s: string) {
  return new ReadableStream<Uint8Array>({
    start(c) {
      for (const b of new TextEncoder().encode(s)) c.enqueue(Uint8Array.of(b))
      c.close()
    },
  })
}
it('按字节拆分 UTF-8、中英文、注释、多行和两个推理字段', async () => {
  const arr: Delta[] = []
  const result = await consume(
    packets(
      ': ok\r\n\r\ndata: {"choices":[\r\ndata: {"delta":{"reasoning":"思"}}]}\r\n\r\ndata: {"choices":[{"delta":{"reasoning_content":"考"}}]}\n\ndata: {"choices":[{"delta":{"content":"文A"},"finish_reason":"stop"}]}\n\ndata: {"usage":{"total_tokens":12}}\n\ndata: [DONE]\n\n',
    ),
    (d) => arr.push(d),
  )
  expect(arr).toEqual([{ reasoning: '思' }, { reasoning_content: '考' }, { content: '文A' }])
  expect(result).toEqual({ total: 12, finish: 'stop' })
})
it.each(['[DONE]', '{}', '{"error":{}}', '{', '{"choices":[{"finish_reason":"stop"}]}'])(
  '拒绝异常或提前中断 %s',
  async (chunk) => {
    await expect(consume(packets('data: ' + chunk + '\n\n'), () => {})).rejects.toThrow()
  },
)
it('错误提示可读', () => {
  for (const s of [401, 403, 413, 429, 502, 503, 504]) expect(explain(s)).toMatch(/[一-龥]/)
})
it('禁用脚本、图片、危险链接、信任型公式和代码注入', () => {
  const html = render(
    '<script>alert(0)</script>\n<img src=x onerror=x> ![a](https://x) [click](javascript:alert(1)) $\\href{javascript:alert(1)}{x}$\n\n~~~html\n</code><iframe>\n~~~',
  )
  expect(html).not.toMatch(/<script|<img|<iframe|href=|<svg/i)
  expect(html).toContain('复制代码')
})
it('表格、列表与公式', () => {
  const html = render('a | b\n---|---\n1|2\n\n- $x^2$')
  for (const v of ['<table>', '<li>', 'class="katex"']) expect(html).toContain(v)
})
