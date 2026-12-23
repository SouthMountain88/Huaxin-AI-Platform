<script setup lang="ts">
import { modelName } from '../modelName'
import { computed, onMounted, onBeforeUnmount, ref } from 'vue'
import { Refresh } from '@element-plus/icons-vue'
import { api, stamp } from '../api'
import { dateAt, num, title } from '../console'
import Plot from '../Plot.vue'
type Row = Record<string, any>
const account = ref<Row>(),
  today = ref<Row>(),
  month = ref<Row>(),
  days = ref(7),
  model = ref(''),
  keyId = ref('')
const keys = ref<Row[]>([]),
  daily = ref<Row[]>([]),
  channels = ref<Row[]>([]),
  logs = ref<Row[]>([]),
  detail = ref<Row>()
const page = ref(1),
  total = ref(0),
  err = ref(''),
  loading = ref(false),
  dates = ref<string[]>([])
const life = new AbortController()
let filter: AbortController | undefined, lookup: AbortController | undefined
onBeforeUnmount(() => {
  life.abort()
  filter?.abort()
  lookup?.abort()
})
async function get(path: string, params: Row = {}, signal = life.signal) {
  return (await api.get('/me/' + path, { params, signal })).data
}
async function searchKeys(q = '') {
  lookup?.abort()
  const a = (lookup = new AbortController())
  try {
    const data = await get('api-keys', { q, page_size: 100 }, a.signal)
    if (!a.signal.aborted) keys.value = data.items
  } catch (e) {
    if (!a.signal.aborted) err.value = (e as Error).message
  }
}
async function refresh() {
  try {
    const [m, d, b] = await Promise.all([
      get('models'),
      get('usage', { group_by: 'all' }),
      get('usage', { group_by: 'all', period: 'month' }),
    ])
    account.value = m
    today.value = d.items[0] ?? {}
    month.value = b.items[0] ?? {}
  } catch (e) {
    err.value = (e as Error).message
  }
}
async function query(p = 1) {
  filter?.abort()
  const a = (filter = new AbortController())
  loading.value = true
  err.value = ''
  const range = Array.from({ length: days.value }, (_, i) => dateAt(i + 1 - days.value))
  const params = {
    from: range[0],
    to: dateAt(1),
    model_id: model.value || undefined,
    api_key_id: keyId.value || undefined,
  }
  try {
    const [records, series, sources] = await Promise.all([
      get('requests', { ...params, page: p, page_size: 10 }, a.signal),
      p === 1 ? get('usage', { ...params, group_by: 'day', page_size: 30 }, a.signal) : null,
      p === 1 ? get('usage', { ...params, group_by: 'channel' }, a.signal) : null,
    ])
    if (a.signal.aborted) return
    page.value = p
    total.value = records.total
    logs.value = records.items
    if (series) {
      dates.value = range
      daily.value = series.items
      channels.value = sources.items
    }
  } catch (e) {
    if (!a.signal.aborted) {
      err.value = (e as Error).message
      logs.value = []
      total.value = 0
      daily.value = []
      channels.value = []
    }
  } finally {
    if (!a.signal.aborted) loading.value = false
  }
}
function reload() {
  void query()
  void refresh()
  void searchKeys()
}
onMounted(reload)
function period(n: number) {
  days.value = n
  void query()
}
async function inspect(id: string) {
  try {
    detail.value = await get('requests/' + id)
  } catch (e) {
    err.value = (e as Error).message
  }
}
function remaining(row: Row, cap: number) {
  if (row.unknown_count || row.reserved_unknown_count) return '待核实'
  return num(Math.max(0, cap - Number(row.known_tokens ?? 0) - Number(row.reserved_tokens ?? 0)))
}
const sum = (k: string) => daily.value.reduce((n, r) => n + Number(r[k] || 0), 0)
const lines = computed(() => {
  function line(key: string) {
    return dates.value.map((d) => {
      const n = daily.value.find((row) => row.group === d)?.[key]
      return n == null ? null : Number(n)
    })
  }
  return { 实际: line('actual_tokens'), 估算: line('estimated_tokens') }
})
const breakdown = computed(() => ({ 请求: channels.value.map((c) => c.request_count) }))
const fields: Record<string, string> = {
  request_id: '请求编号',
  model_id: '模型',
  key_prefix: 'Key 前缀',
  status_code: 'HTTP',
  input_tokens: '输入 Token',
  output_tokens: '输出 Token',
  query_tokens: '查询 Token',
  document_tokens: '文档 Token',
  total_tokens: '合计 Token',
  reserved_tokens: '在途预留',
  vector_count: '向量数',
  scored_document_count: '评分文档数',
  latency_ms: '耗时 ms',
  ttft_ms: '首字 ms',
  error_type: '异常类型',
}
</script>
<template>
  <div class="page-head">
    <div>
      <h1>个人用量中心</h1>
      <p>上海时间 · 额度按本人全部调用计算，以下筛选仅影响图表和记录</p>
    </div>
    <el-button :icon="Refresh" :loading="loading" @click="reload">刷新</el-button>
  </div>
  <el-alert v-if="err" type="error" :title="err" :closable="false" />
  <div class="kpis" v-if="account && today && month">
    <div class="panel kpi">
      <span>今日已结算请求</span><strong>{{ num(today.request_count ?? 0) }}</strong
      ><small>拒绝 {{ today.rejected_count ?? 0 }} 笔 · 不计消耗</small>
    </div>
    <div class="panel kpi" v-for="(r, i) in [today, month]" :key="i">
      <span>{{ i ? '本月' : '今日' }}已知 Token</span>
      <strong>{{ r.known_tokens == null ? (r.unknown_count ? '未知' : '—') : num(r.known_tokens) }}</strong>
      <small
        >额度 {{ num(i ? account.quota.monthly_tokens : account.quota.daily_tokens) }}<br />剩余参考
        {{ remaining(r, i ? account.quota.monthly_tokens : account.quota.daily_tokens) }}</small
      >
      <progress v-if="!r.unknown_count && !r.reserved_unknown_count && (i ? account.quota.monthly_tokens : account.quota.daily_tokens)>0"
        class="quota-meter" :aria-label="i?'本月已知及预留占比':'今日已知及预留占比'"
        :value="Number(r.known_tokens??0)+Number(r.reserved_tokens??0)"
        :max="i ? account.quota.monthly_tokens : account.quota.daily_tokens"></progress>
    </div>
    <div class="panel kpi">
      <span>在途预留 Token</span
      ><strong>{{ month.reserved_unknown_count ? '待核实' : num(month.reserved_tokens ?? 0) }}</strong
      ><small>{{ month.in_progress ?? 0 }} 笔未结算 · 本月</small>
    </div>
    <div class="panel kpi">
      <span>本月未知计量</span><strong>{{ month.unknown_count ?? 0 }}</strong
      ><small>今日 {{ today.unknown_count ?? 0 }} 笔</small>
    </div>
  </div>
  <p class="hint">软配额仅供准入参考。预留不算实际消耗，未知用量不按零处理，缺少已知值时图表留空。</p>
  <div class="row wrap block">
    <div class="seg">
      <button v-for="n in [7, 30]" :key="n" :class="{ chosen: days === n }" @click="period(n)">
        近 {{ n }} 天
      </button>
    </div>
    <div class="selectors">
      <el-select v-model="model" clearable placeholder="全部模型" aria-label="模型筛选" @change="query()"
        ><el-option v-for="m in account?.items" :key="m.model_id" :value="m.model_id" :label="modelName(m.model_id)"
      /></el-select>
      <el-select
        v-model="keyId"
        clearable
        filterable
        remote
        :remote-method="searchKeys"
        placeholder="全部 Key 与网页"
        aria-label="Key 筛选"
        @change="query()"
        ><el-option v-for="k in keys" :key="k.id" :value="k.id" :label="k.name + ' · ' + k.key_prefix"
      /></el-select>
    </div>
  </div>
  <div class="charts">
    <Plot name="每日用量" unit="Token" :labels="dates.map((d) => d.slice(5))" :lines="lines" />
    <Plot
      name="已结算请求来源"
      unit="次"
      :labels="channels.map((c) => title(c.group))"
      :lines="breakdown"
      kind="pie"
    />
  </div>
  <section class="panel block" v-loading="loading">
    <div class="panel-head">
      <h2>调用记录</h2>
      <div class="stats">
        成功 {{ sum('success_count') }}　异常 {{ sum('request_count') - sum('success_count') }}　拒绝
        {{ sum('rejected_count') }}　未知 {{ sum('unknown_count') }}
      </div>
    </div>
    <el-table :data="logs" empty-text="该时段暂无调用">
      <el-table-column label="时间" min-width="170"
        ><template #default="{ row }">{{ stamp(row.created_at) }}</template></el-table-column
      >
      <el-table-column label="模型" prop="model_id" min-width="160"><template #default="{ row }">{{ modelName(row.model_id) }}</template></el-table-column>
      <el-table-column label="来源" min-width="136"
        ><template #default="{ row }">{{ row.key_prefix || title(row.channel) }}</template></el-table-column
      >
      <el-table-column label="状态" width="94"
        ><template #default="{ row }">{{ title(row.status) }}</template></el-table-column
      >
      <el-table-column label="计量 · Token" min-width="130"
        ><template #default="{ row }">{{
          row.status === 'rejected'
            ? '不计消耗'
            : row.status === 'in_progress'
              ? '结算中'
              : title(row.token_source) + ' · ' + num(row.total_tokens)
        }}</template></el-table-column
      >
      <el-table-column label="耗时" width="106"
        ><template #default="{ row }">{{ num(row.latency_ms, ' ms') }}</template></el-table-column
      >
      <el-table-column fixed="right" width="70"
        ><template #default="{ row }"
          ><el-button link type="primary" @click="inspect(row.request_id)">详情</el-button></template
        ></el-table-column
      >
    </el-table>
    <div class="toolbar">
      <el-pagination
        layout="total,prev,pager,next"
        :pager-count="5"
        :current-page="page"
        :page-size="10"
        :total="total"
        @current-change="query"
      />
    </div>
  </section>
  <el-dialog :model-value="!!detail" title="调用详情" width="510px" @close="detail = undefined"
    ><template v-if="detail">
      <p>
        {{ title(detail.channel) }} · {{ title(detail.status) }} · {{ title(detail.token_source) }}　{{
          stamp(detail.created_at)
        }}
      </p>
      <dl class="pairs">
        <template v-for="(v, k) in fields" :key="k"
          ><dt>{{ v }}</dt>
          <dd>{{ k === 'model_id' && detail[k] ? modelName(detail[k]) : detail[k] ?? '—' }}</dd></template
        >
      </dl>
    </template></el-dialog
  >
</template>
<style scoped>
.selectors {
  display: flex;
  gap: 10px;
  width: min(100%, 430px);
}
.selectors > * {
  min-width: 0;
}
.stats {
  font-size: 13px;
  color: var(--body);
}
.kpi small {
  line-height: 1.65;
}
</style>
