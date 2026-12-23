import { ref, watchEffect } from 'vue'
export const modes = { system:'跟随系统', light:'浅色', dark:'深色' }
type Mode = keyof typeof modes
const key = 'huaxin.appearance'
const saved = localStorage.getItem(key)
export const mode = ref<Mode>(saved==='dark'||saved==='light' ? saved : 'system')
const scheme = matchMedia('(prefers-color-scheme: dark)')
const systemDark = ref(scheme.matches)
scheme.addEventListener('change', e => {systemDark.value=e.matches})
export const dark = ref(false)
watchEffect(() => {
  dark.value = mode.value === 'system' ? systemDark.value : mode.value === 'dark'
  document.documentElement.classList.toggle('dark',dark.value)
  if (mode.value === 'system') localStorage.removeItem(key)
  else localStorage.setItem(key,mode.value)
})
