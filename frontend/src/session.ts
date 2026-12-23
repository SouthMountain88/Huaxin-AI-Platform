import { defineStore } from 'pinia'
import { api, setCsrf } from './api'

export interface Person {
  id: string
  username: string
  display_name: string
  role: 'employee' | 'admin' | 'developer'
  must_change_password: boolean
  version: number
}
interface Session {
  user: Person
  expires_at: string
  csrf_token: string
}

export function destination(user: Person | null, path: string) {
  if (!user) return path === '/login' || path === '/register' ? true : '/login'
  if (user.must_change_password) return path === '/change-password' ? true : '/change-password'
  const admin = user.role === 'admin'
  if (path === '/' || path === '/login' || path === '/register' || path === '/change-password')
    return admin ? '/admin/dashboard' : '/workspace/chat'
  if (path.startsWith('/admin/') && !admin) return '/workspace/chat'
  return true
}

// Only notify sibling tabs of an identity change. Never share credentials or user data.
export const sessionChannel =
  typeof window !== 'undefined' && 'BroadcastChannel' in window ? new BroadcastChannel('huaxin-session') : null
export function notifySessionChange() {
  sessionChannel?.postMessage('changed')
}

export const useSession = defineStore('auth', {
  state: () => ({ user: null as Person | null, expires: '' }),
  actions: {
    set(data?: Session) {
      setCsrf(data?.csrf_token ?? '')
      this.user = data?.user ?? null
      this.expires = data?.expires_at ?? ''
    },
    async refresh() {
      try {
        this.set((await api.get<Session>('/auth/session')).data)
      } catch (error) {
        this.set()
        if ((error as { status?: number }).status !== 401) throw error
      }
    },
    async login(username: string, password: string) {
      this.set((await api.post<Session>('/auth/login', { username, password })).data)
      notifySessionChange()
    },
    async logout() {
      await api.post('/auth/logout')
      notifySessionChange()
      this.set()
    },
  },
})
