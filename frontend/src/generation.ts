export interface Range {
  min: number
  max: number
  default: number
}
export interface Capabilities {
  temperature: Range
  top_p: Range
  max_output_tokens: number
}
export type Generation = { temperature: number; top_p: number; max_tokens: number }
export function defaults(m: Capabilities): Generation {
  return { temperature: m.temperature.default, top_p: m.top_p.default, max_tokens: m.max_output_tokens }
}
export function valid(o: Generation, m: Capabilities) {
  return (
    Number.isInteger(o.max_tokens) &&
    o.max_tokens > 0 &&
    o.max_tokens <= m.max_output_tokens &&
    (['temperature', 'top_p'] as const).every(
      (k) => Number.isFinite(o[k]) && o[k] >= m[k].min && o[k] <= m[k].max,
    )
  )
}
// Auto already uses the full available generation budget. Do not alias it as "detailed".
export const briefLimit = 256
export function lengths(cap: number) {
  const choices = [{ label: '自动', size: cap }]
  if (cap > briefLimit) choices.push({label: '简洁', size: briefLimit})
  return choices
}
export function usageLabel(profile: string, source: string, total: unknown) {
  if (profile === 'local_mock') return total == null || source === 'unknown' ? '模拟用量未知' : '模拟用量'
  if (total == null) return '未知计量'
  return source === 'actual' ? '真实计量' : source === 'estimated' ? '估算计量' : '未知计量'
}
