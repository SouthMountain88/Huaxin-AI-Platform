import { onMounted, onBeforeUnmount, ref } from 'vue'
import { api, stamp } from './api'
export const missing = '—'
export const num = (v: any, unit = '') =>
  v == null ? missing : Number(v).toLocaleString('zh-CN', { maximumFractionDigits: 2 }) + unit
export const gib = (n: any) =>
  n > 0 && n < 10737418 ? num(n / 1048576, ' MiB') : num(n == null ? null : n / 1073741824, ' GiB')
export const rate = (n: number, d: number) => (d ? num((100 * n) / d, '%') : missing)
export const types: Record<string, string> = {
  api_key: 'API Key',
  playground: '网页体验',
  probe: '管理探测',
  person: '人员',
  service: '服务',
  succeeded: '成功',
  failed: '失败',
  timeout: '超时',
  in_progress: '结算中',
  rejected: '拒绝',
  disconnected: '已断开',
  actual: '实际',
  estimated: '估算',
  unknown: '未知',
  healthy: '正常',
  unavailable: '不可用',
  unchecked: '尚未检查',
  stale: '已过期',
  mock: 'Mock · 模拟数据',
  local: '本地开发机',
  server: '服务器',
}
export const title = (s: string) => types[s] ?? s ?? missing
export function dateAt(offset = 0) {
  return stamp(new Date(Date.now() + offset * 86400000).toISOString()).slice(0, 10)
}
export function nextDate(date: string) {
  return new Date(Date.parse(date) + 86400000).toISOString().slice(0, 10)
}
export function usePoll(path: string, period = 5000) {
  const data = ref<any>(),
    error = ref(''),
    loading = ref(false)
  let timer = 0,
    disposed = false,
    controller: AbortController
  async function refresh() {
    clearTimeout(timer)
    if (disposed || loading.value || document.hidden) return
    loading.value = true
    controller = new AbortController()
    try {
      const response = await api.get(path, { signal: controller.signal })
      if (!disposed) {
        data.value = response.data
        error.value = ''
      }
    } catch (e) {
      if (!disposed) error.value = (e as Error).message
    } finally {
      loading.value = false
      if (!disposed && !document.hidden) timer = window.setTimeout(refresh, period)
    }
  }
  onMounted(() => {
    void refresh()
    document.addEventListener('visibilitychange', refresh)
  })
  onBeforeUnmount(() => {
    disposed = true
    controller?.abort()
    clearTimeout(timer)
    document.removeEventListener('visibilitychange', refresh)
  })
  return { data, error, loading, refresh }
}
