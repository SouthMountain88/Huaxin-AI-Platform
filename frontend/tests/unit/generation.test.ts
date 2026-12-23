import { it, expect } from 'vitest'
import { defaults, valid, lengths, usageLabel } from '../../src/generation'
const m = {
  temperature: { min: 0, max: 2, default: 0.7 },
  top_p: { min: 0.01, max: 1, default: 0.9 },
  max_output_tokens: 1024,
}
it('uses effective model defaults without overriding sampling controls', () => {
  expect(defaults(m)).toEqual({temperature:0.7,top_p:0.9,max_tokens:1024})
  expect(defaults({...m,temperature:{...m.temperature,default:0.56}}).temperature).toBe(0.56)
  for (const c of lengths(m.max_output_tokens)) expect(valid({...defaults(m), max_tokens:c.size},m)).toBe(true)
  expect(valid({ ...defaults(m), top_p: 0 }, m)).toBe(false)
  expect(valid({ ...defaults(m), temperature: 2.01 }, m)).toBe(false)
  expect(valid({ ...defaults(m), max_tokens: 1025 }, m)).toBe(false)
})
it('never offers unavailable options for a reduced account cap', () => {
  for (const cap of [1, 128, 256, 401, 512, 780, 1024]) {
    const choices = lengths(cap).map((c) => c.size)
    expect(choices).toEqual(cap>256 ? [cap,256] : [cap])
    expect(Math.max(...choices)).toBe(cap)
    expect(new Set(choices).size).toBe(choices.length)
  }
})
it('keeps simulated, real and unknown usage distinct', () => {
  expect(usageLabel('local_mock', 'actual', 100)).toBe('模拟用量')
  expect(usageLabel('local_mock', 'unknown', null)).toBe('模拟用量未知')
  expect(usageLabel('phase5_real', 'actual', 100)).toBe('真实计量')
  expect(usageLabel('phase5_real', 'estimated', 100)).toBe('估算计量')
  expect(usageLabel('phase5_real', 'unknown', null)).toBe('未知计量')
  expect(usageLabel('phase5_real', 'actual', null)).toBe('未知计量')
})
