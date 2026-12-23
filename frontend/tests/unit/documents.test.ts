import { expect, it } from 'vitest'
import { fitHistory } from '../../src/documents'
const message = { role: 'user', content: '第九章的规定是什么？' }
const body = {
  attachments: [{ id: 'example' }],
  messages: [
    { role: 'user', content: '旧问题' },
    { role: 'assistant', content: '旧答复'.repeat(100) },
    message,
  ],
}
const bytes = (x: unknown) => new TextEncoder().encode(JSON.stringify(x)).length
it('按序列化字节成对缩减历史并保留附件与问题', () => {
  expect(fitHistory(body, bytes(body)).wire).toEqual(body)
  expect(fitHistory(body, bytes(body) - 1)).toEqual({ wire: { ...body, messages: [message] }, omitted: 1 })
  expect(body.messages.length).toBe(3)
})
it('当前问题本身超限时不擅自截断', () => {
  const cap = bytes({ ...body, messages: [message] })
  expect(fitHistory(body, cap).wire.messages[0]).toEqual(message)
  expect(() => fitHistory(body, cap - 1)).toThrow('question_too_large')
})
