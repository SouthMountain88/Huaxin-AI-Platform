<script setup lang="ts">
import { ref, onMounted } from 'vue'
import Plot from './Plot.vue'
import { api, stamp } from './api'
import { dateAt, title } from './console'
const p = defineProps<{ user: any }>()
const rows = ref<any[]>([]),
  logs = ref<any[]>([]),
  keys = ref<any[]>([]),
  err = ref(''),
  page = ref(1),
  total = ref(0)
async function list(n = 1) {
  try {
    const { data } = await api.get('/admin/api-keys', {
      params: { user_id: p.user.id, page: n, page_size: 5 },
    })
    keys.value = data.items
    page.value = n
    total.value = data.total
  } catch (e) {
    err.value = (e as Error).message
  }
}
onMounted(async () => {
  const params = { user_id: p.user.id, from: dateAt(-29) }
  try {
    await list()
    rows.value = (
      await api.get('/admin/usage', { params: { ...params, group_by: 'day', page_size: 30 } })
    ).data.items
    logs.value = (await api.get('/admin/requests', { params: { ...params, page_size: 5 } })).data.items
  } catch (e) {
    err.value = (e as Error).message
  }
})
</script>
<template>
  <p v-if="err">{{ err }}</p>
  <p class="hint">今日 / 本月已知 Token　{{ user.today_tokens ?? '—' }} / {{ user.month_tokens ?? '—' }}</p>
  <Plot
    class="block"
    name="近 30 天有调用的日期"
    unit="Token"
    :labels="rows.map((r) => r.group.slice(5))"
    :lines="{ 已知: rows.map((r) => r.known_tokens) }"
  />
  <h3 class="block">API Key</h3>
  <el-table :data="keys"
    ><el-table-column prop="name" label="名称" /><el-table-column
      prop="key_prefix"
      label="前缀"
    /><el-table-column label="有效期"
      ><template #default="{ row }">{{ stamp(row.expires_at).slice(0, 10) }}</template></el-table-column
    ></el-table
  >
  <el-pagination
    v-if="total > 5"
    :total="total"
    :page-size="5"
    :current-page="page"
    layout="prev,pager,next"
    @current-change="list"
  />
  <h3 class="block">最近调用</h3>
  <p class="hint" v-if="!logs.length">近 30 天暂无调用</p>
  <p class="hint" v-for="r of logs">{{ stamp(r.created_at) }} · {{ r.model_id }} · {{ title(r.status) }}</p>
</template>
