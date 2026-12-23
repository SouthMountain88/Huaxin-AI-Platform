import axios from 'axios'

export const roles: Record<string, string> = { admin: '管理员', employee: '普通员工', developer: '开发者' }
export const actions: Record<string, string> = {
  'registration.submit':'提交注册申请',
  'registration.approved':'通过注册申请',
  'registration.rejected':'拒绝注册申请',
  'registration.review':'审核注册申请',
  'usage.export': '导出用量',
  'user.import': '批量导入',
  'model.limits': '模型并发调整',
  'cleanup.run': '清理任务',
  'cleanup.batch': '清理批次',
  login: '登录',
  logout: '退出登录',
  'password.change': '修改密码',
  'admin.bootstrap': '初始化管理员',
  'user.create': '创建用户',
  'user.update': '编辑用户',
  'user.disable': '禁用用户',
  'user.enable': '启用用户',
  'user.role': '修改角色',
  'user.permissions': '调整模型权限',
  'user.reset_password': '重置密码',
  'settings.update': '修改系统设置',
  'key.issue': '签发 Key',
  'key.update': '调整 Key',
  'key.delete': '删除 Key',
  'key.disable': '禁用 Key',
  'key.unfreeze': '解冻 Key',
  'model.probe': '模型探测',
  'meter.unknown': '用量未知',
  'meter.pause': '计量暂停',
  'meter.trial': '计量试行',
  'meter.reset': '计量恢复',
}
export function stamp(iso: string) {
  if (!iso) return '—'
  return new Date(iso).toLocaleString('sv-SE', { timeZone: 'Asia/Shanghai', hour12: false })
}
export const api = axios.create({ baseURL: '/api/v1', timeout: 12000 })
let csrf = ''
export function setCsrf(token: string) {
  csrf = token
}
api.interceptors.request.use((config) => {
  if (csrf && config.method !== 'get' && config.url !== '/auth/login')
    config.headers.set('X-CSRF-Token', csrf)
  return config
})
api.interceptors.response.use(
  (res) => res,
  (err) => {
    err.message =
      err.response?.data?.message ??
      err.response?.data?.error?.code ??
      err.response?.data?.code ??
      (err.response ? '操作失败，请稍后重试' : '管理服务未响应，请检查连接')
    if (err.response?.status === 401 && !['/auth/login', '/auth/session'].includes(err.config?.url))
      window.dispatchEvent(new Event('session-expired'))
    if (err.response?.data?.code === 'forbidden') window.dispatchEvent(new Event('role-changed'))
    // Keep status for conflict handling, never propagate request credentials.
    return Promise.reject(
      Object.assign(new Error(err.message), {
        status: err.response?.status,
        response: { status: err.response?.status },
      }),
    )
  },
)

export function streamHeaders() {
  return {
    'Content-Type': 'application/json',
    Accept: 'text/event-stream',
    'X-CSRF-Token': csrf,
    'X-HX-Workspace': 'chat',
  }
}
