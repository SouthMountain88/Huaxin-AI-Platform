import { expect, it, describe } from 'vitest'
import { destination, type Person } from '../../src/session'
import { stamp } from '../../src/api'
const staff: Person = {
  id: 'local',
  username: 'test',
  role: 'employee',
  version: 1,
  must_change_password: false,
  display_name: '测试',
}
describe('控制台访问', () => {
  it('匿名不能进入管理端', () => expect(destination(null, '/admin/users')).toBe('/login'))
  it('初始密码不能进入任一工作区', () => {
    for (const path of ['/admin/dashboard', '/workspace/profile'])
      expect(destination({ ...staff, role: 'admin', must_change_password: true }, path)).toBe(
        '/change-password',
      )
  })
  it.each(['employee', 'developer'] as const)('%s 只能使用个人工作区', (role) => {
    expect(destination({ ...staff, role }, '/admin/roles')).toBe('/workspace/chat')
    expect(destination({ ...staff, role }, '/workspace/profile')).toBe(true)
  })
  it('管理员可以访问两个工作区', () => {
    const admin = { ...staff, role: 'admin' as const }
    expect(destination(admin, '/login')).toBe('/admin/dashboard')
    expect(destination(admin, '/workspace/profile')).toBe(true)
  })
  it('上海时区跨日', () => expect(stamp('2026-01-01T16:01:02Z')).toBe('2026-01-02 00:01:02'))
})
