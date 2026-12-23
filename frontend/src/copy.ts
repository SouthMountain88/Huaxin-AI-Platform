import { ElMessage } from 'element-plus'

export function submissionId() {
  if (typeof crypto.randomUUID === 'function') return crypto.randomUUID()
  const bytes = crypto.getRandomValues(new Uint8Array(16))
  bytes[6] = (bytes[6] & 15) | 64
  bytes[8] = (bytes[8] & 63) | 128
  const s = Array.from(bytes, b => b.toString(16).padStart(2, '0')).join('')
  return [s.slice(0,8), s.slice(8,12), s.slice(12,16), s.slice(16,20), s.slice(20)].join('-')
}

export async function copyText(text: string) {
  try {
    if (navigator.clipboard?.writeText) await navigator.clipboard.writeText(text)
    else {
      const focus = document.activeElement as HTMLElement | null
      const field = document.createElement('textarea')
      field.style.cssText = 'position:fixed;top:0;left:0;opacity:0'
      field.readOnly = true
      field.value = text
      ;(focus?.closest('[role=dialog]') || document.body).append(field)
      try {
        field.focus()
        field.select()
        if (!document.execCommand('copy')) throw Error('copy unavailable')
      } finally {
        field.value = ''
        field.remove()
        focus?.focus({ preventScroll: true })
      }
    }
    ElMessage.success('已复制')
  } catch {
    ElMessage.warning('无法访问剪贴板，请手动选择并复制')
  }
}
