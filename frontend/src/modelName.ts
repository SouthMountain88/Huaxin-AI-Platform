/** Display only. Never use labels as values, request fields or API examples. */
export function modelName(id: string, admin = false, fallback = id) {
  return id === 'qwen3.8-27b' ? (admin ? '千问3.8（27B FP8）' : '千问3.8') : fallback
}
