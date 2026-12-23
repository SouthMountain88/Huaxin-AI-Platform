import { computed, ref, watch } from 'vue'
import { defineStore } from 'pinia'
import { api } from './api'
import { useSession } from './session'

export const usePending = defineStore('registration-pending', () => {
  const session = useSession()
  const count = ref<number>()
  const unavailable = ref(false)
  const owner = computed(() => {
    const user = session.user
    return user?.role === 'admin' && !user.must_change_password ? user.id : undefined
  })
  let sequence = 0

  // Both list and poll responses include the unfiltered total. Ignore stale replies.
  function startRead() {
    const ticket = ++sequence
    return (value?: number) => {
      if (!owner.value || ticket !== sequence) return
      unavailable.value = value === undefined || !Number.isSafeInteger(value) || value < 0
      count.value = unavailable.value ? undefined : value
    }
  }

  watch(owner, (id, _, cleanup) => {
    count.value = undefined
    unavailable.value = false
    if (!id) return
    const controller = new AbortController()
    async function poll() {
      const finish = startRead()
      try {
        const { data } = await api.get('/admin/registrations', {
          params: { page_size: 1, status: 'pending' },
          signal: controller.signal,
        })
        finish(data.pending)
      } catch {
        finish()
      }
    }
    const timer = setInterval(poll, 30_000)
    cleanup(() => {
      ++sequence
      clearInterval(timer)
      controller.abort()
    })
    void poll()
  }, { immediate: true, flush: 'sync' })

  const label = computed(() => unavailable.value ? '!' : !count.value ? '' :
    count.value > 99 ? '99+' : String(count.value))
  return { count, unavailable, label, startRead }
})
