import { ref } from 'vue'
// Only public deployment metadata. No credentials or account data.
export const official=import.meta.env.MODE==='intranet'
export const environment = ref(['phase5-real','intranet'].includes(import.meta.env.MODE) ? 'phase5_real' : 'local_mock')
