import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import { createPinia, setActivePinia, disposePinia, type Pinia } from 'pinia'
import { usePending } from '../../src/pending'
import { useSession } from '../../src/session'
import { api } from '../../src/api'

let pinia: Pinia
beforeEach(() => {
  vi.useFakeTimers()
  pinia = createPinia()
  setActivePinia(pinia)
})
afterEach(() => {
  disposePinia(pinia)
  vi.restoreAllMocks()
  vi.useRealTimers()
})
const admin = { id: '1', role: 'admin', display_name:'A', username:'admin', version:1, must_change_password:false } as const

test('only eligible administrators poll, once per interval and never after logout', async () => {
  const get = vi.spyOn(api,'get').mockResolvedValue({data:{pending:5}})
  const session = useSession(), state = usePending()
  session.user = {...admin,role:'employee'}
  session.user = {...admin,must_change_password:true}
  expect(get).not.toHaveBeenCalled()
  session.user = admin
  expect(get).toHaveBeenCalledTimes(1)
  session.user = {...admin}
  await vi.advanceTimersByTimeAsync(29999)
  expect(get).toHaveBeenCalledTimes(1)
  expect(state.label).toBe('5')
  await vi.advanceTimersByTimeAsync(1)
  expect(get).toHaveBeenCalledTimes(2)
  session.set()
  expect(get.mock.calls[1][1]?.signal?.aborted).toBe(true)
  await vi.advanceTimersByTimeAsync(60000)
  expect(get).toHaveBeenCalledTimes(2)
  expect(state.label).toBe('')
})

test('unknown, zero and capped totals are distinct and recover after failure', async () => {
  vi.spyOn(api,'get').mockRejectedValueOnce(new Error()).mockResolvedValue({data:{pending:0}})
  useSession().user=admin
  const state=usePending()
  await vi.advanceTimersByTimeAsync(1)
  expect(state.label).toBe('!')
  expect(state.count).toBeUndefined()
  await vi.advanceTimersByTimeAsync(30000)
  expect(state.label).toBe('')
  expect(state.count).toBe(0)
  for(const n of [1,99,100,9999]){
    state.startRead()(n)
    expect(state.label).toBe(n>99?'99+':String(n))
    expect(state.count).toBe(n)
  }
})

test('older poll cannot overwrite review or leak across identities', () => {
  vi.spyOn(api,'get').mockResolvedValue({data:{pending:42}})
  useSession().user=admin
  const state=usePending(), old=state.startRead()
  state.startRead()(2)
  old(9)
  expect(state.count).toBe(2)
  const late=state.startRead()
  useSession().user={...admin,id:'2'}
  late(5)
  expect(state.count).toBeUndefined()
})
