<script setup lang="ts">
import { ref, reactive, onMounted, computed } from 'vue'
import { useRoute } from 'vue-router'
import { ElMessage } from 'element-plus'
import { api, stamp } from '../api'
import Plot from '../Plot.vue'
import { dateAt, nextDate, num, title, rate } from '../console'
const logs = useRoute().path.endsWith('requests')
const query = reactive<Record<string, string>>({ from: dateAt(-6), to: dateAt() })
const current = ref<Record<string, string>>({})
const busy = ref(false),
  failed = ref(''),
  page = ref(1),
  rows = ref<any[]>([]),
  total = ref(0),
  detail = ref<any>()
const users = ref<any[]>([]),
  keys = ref<any[]>([]),
  models = ref<any[]>([])
const report = ref<Record<string, any[]>>({}),
  today = ref<any>(),
  month = ref<any>()
const summary = computed(() => report.value.all?.[0] || {})
const filters: Record<string, string[]> = {
  channel: ['api_key', 'playground', 'probe'],
  account_type: ['person', 'service'],
  ...(logs
    ? {
        status: ['in_progress', 'succeeded', 'failed', 'timeout', 'disconnected', 'rejected'],
        token_source: ['actual', 'estimated', 'unknown'],
      }
    : {}),
}
const names: Record<string, string> = {
  channel: '渠道',
  account_type: '账号类型',
  status: '请求状态',
  token_source: '计量来源',
}
const fields: Record<string, string> = {
  request_id: '请求编号',
  owner: '用户',
  account_type: '账号类别',
  key_prefix: 'Key 前缀',
  channel: '渠道',
  model_id: '模型',
  endpoint: '接口',
  status: '最终状态',
  status_code: 'HTTP 状态码',
  created_at: '开始时间',
  finished_at: '结束时间',
  error_type: '异常类型',
  latency_ms: '耗时 (ms)',
  ttft_ms: 'TTFT (ms)',
  input_tokens: '输入 Token',
  input_source: '输入来源',
  output_tokens: '输出 Token',
  output_source: '输出来源',
  total_tokens: '总 Token',
  token_source: '总量来源',
  query_tokens: 'Query Token',
  query_source: 'Query 来源',
  document_tokens: '文档 Token',
  document_source: '文档来源',
  reserved_tokens: '在途预留',
  vector_count: '向量数',
  scored_document_count: '评分文档',
  settings_version: '平台版本',
  user_version: '用户版本',
  key_version: 'Key 版本',
  model_version: '模型版本',
}
const dimensions = ['day', 'model', 'user', 'key', 'channel', 'all']
const pick = (k: string) => report.value[k] || []
const numbers = (k: string) => pick(k).map((r) => r.known_tokens)
const labels = (k: string) => pick(k).map((r) => String(r.label || title(r.group)).slice(0, 28))
function range(n: number) {
  query.from = n === 0 ? dateAt().slice(0, 8) + '01' : dateAt(1 - n)
  query.to = dateAt()
  load()
}
async function search(kind: string, q = '') {
  try {
    const r = await api.get('/admin/' + kind, { params: { q, page_size: 100 } })
    if (kind === 'users') users.value = r.data.items
    else if (kind === 'models') models.value = r.data.items
    else keys.value = r.data.items
  } catch {
    ElMessage.warning('筛选项加载失败，请重试')
  }
}
async function load(n = 1) {
  if (busy.value) return
  if (!query.from || !query.to || query.from > query.to) return ElMessage.warning('请核对起止日期')
  busy.value = true
  failed.value = ''
  try {
    const args = Object.fromEntries(
      Object.entries({ ...query, to: nextDate(query.to) }).filter(([, v]) => v),
    )
    if (logs) {
      const res = (await api.get('/admin/requests', { params: { ...args, page: n, page_size: 15 } })).data
      rows.value = res.items
      total.value = res.total
      page.value = n
    } else {
      if (Date.parse(args.to) - Date.parse(args.from) > 92 * 86400000) throw Error('统计范围最多 92 天')
      const fetch = async (group: string, period?: string) =>
        (
          await api.get('/admin/usage', {
            params: {
              ...args,
              group_by: group,
              page_size: 100,
              ...(period ? { period, from: undefined, to: undefined } : {}),
            },
          })
        ).data.items
      const result = await Promise.all([
        ...dimensions.map((k) => fetch(k)),
        fetch('all', 'today'),
        fetch('all', 'month'),
      ])
      today.value = result[6][0]
      month.value = result[7][0]
      report.value = Object.fromEntries(dimensions.map((k, i) => [k, result[i]]))
    }
    current.value = args
  } catch (e) {
    failed.value = (e as Error).message + '，已保留上次查询结果'
  } finally {
    busy.value = false
  }
}
const by = ref('day')
async function download() {
  busy.value = true
  try {
    const res = await api.get('/admin/usage/export', {
      params: { ...current.value, group_by: by.value },
      responseType: 'blob',
    })
    const a = document.createElement('a')
    a.href = URL.createObjectURL(res.data)
    a.download = '华芯用量-' + by.value + '.csv'
    a.click()
    setTimeout(() => URL.revokeObjectURL(a.href), 5000)
  } catch {
    ElMessage.error('导出失败，请缩小日期或分组范围后重试')
  } finally {
    busy.value = false
  }
}
async function inspect(id: string) {
  try {
    detail.value = (await api.get('/admin/requests/' + id)).data
  } catch (e) {
    ElMessage.error((e as Error).message)
  }
}
const part = (r: any, k: string) => {
  const a = r[k + '_actual_tokens'],
    b = r[k + '_estimated_tokens']
  return a == null && b == null ? '—' : num(Number(a) + Number(b))
}
const days = computed(() => {
  if (!current.value.from) return []
  const series = []
  for (let d = current.value.from; d < current.value.to; d = nextDate(d))
    series.push({ date: d, ...pick('day').find((r) => r.group === d) })
  return series
})
const facts = computed(() => {
  const s = summary.value
  return {
    今日请求: today.value?.request_count ?? 0,
    本月请求: month.value?.request_count ?? 0,
    区间结算请求: s.request_count ?? 0,
    请求成功率: rate(s.success_count, s.request_count),
    '已知输入 Token': part(s, 'input'),
    '已知输出 Token': part(s, 'output'),
    '实际 Token': num(s.actual_tokens),
    '估算 Token': num(s.estimated_tokens),
    '未知用量 / 笔': s.unknown_count ?? 0,
    '在途预留 / Token': num(s.reserved_tokens),
    '未知预留 / 笔': s.reserved_unknown_count ?? 0,
    '结算中 / 笔': s.in_progress ?? 0,
    '平均响应 / ms': num(s.average_ms),
    有效耗时样本: s.latency_samples ?? 0,
    'P95 / ms': num(s.p95_ms),
    限流拒绝: s.limited_count ?? 0,
    成功: s.success_count ?? 0,
    失败: s.failed_count ?? 0,
    超时: s.timeout_count ?? 0,
    客户端断开: s.disconnected_count ?? 0,
  }
})
onMounted(() => {
  load()
  Promise.all(['users', 'api-keys', 'models'].map((k) => search(k))).catch(() =>
    ElMessage.warning('部分筛选项加载失败'),
  )
})
function resetView() {
  Object.keys(query).forEach((k) => (query[k] = ''))
  range(7)
}
</script>
<template>
  <div class="page-head">
    <div>
      <h1>{{ logs ? '调用日志' : '用量统计' }}</h1>
      <p>
        上海时间 ·
        {{
          logs
            ? '按开始时间筛选，最终状态与 HTTP 状态分列'
            : '已结算请求包含成功、失败、超时和断开。预留与拒绝不计入消耗。'
        }}
      </p>
    </div>
    <div v-if="!logs" class="row">
      <el-select v-model="by" style="width: 120px"
        ><el-option
          v-for="(v, k) in {
            day: '按日',
            model: '按模型',
            user: '按用户',
            key: '按 Key',
            channel: '按渠道',
            account_type: '按账号类别',
          }"
          :value="k"
          :label="v" /></el-select
      ><el-button :disabled="busy || !current.from" @click="download">导出查询结果</el-button>
    </div>
  </div>
  <section class="panel toolbar report-filters">
    <input type="date" aria-label="开始" v-model="query.from" />至<input
      aria-label="结束"
      type="date"
      v-model="query.to"
    />
    <el-button v-for="n in [1, 7, 0]" @click="range(n)">{{
      n === 1 ? '今日' : n ? '近 7 天' : '本月'
    }}</el-button>
    <el-select
      v-model="query.user_id"
      clearable
      remote
      filterable
      :remote-method="(q: string) => search('users', q)"
      placeholder="用户或工号"
      ><el-option v-for="u in users" :value="u.id" :label="u.display_name + ' · ' + u.username"
    /></el-select>
    <el-select
      v-model="query.api_key_id"
      clearable
      remote
      filterable
      :remote-method="(q: string) => search('api-keys', q)"
      placeholder="Key 前缀"
      ><el-option v-for="u in keys" :value="u.id" :label="u.name + ' · ' + u.key_prefix"
    /></el-select>
    <el-select v-model="query.model_id" clearable placeholder="全部模型"
      ><el-option v-for="m in models" :value="m.model_id" :label="m.model_id"
    /></el-select>
    <el-select v-for="(opts, k) in filters" v-model="query[k]" clearable :placeholder="names[k]"
      ><el-option v-for="o in opts" :label="title(o)" :value="o"
    /></el-select>
    <el-input
      v-if="logs"
      v-model.trim="query.request_id"
      clearable
      placeholder="请求编号"
      @keyup.enter="load()"
    />
    <el-button type="primary" :loading="busy" @click="load()">查询</el-button>
    <el-button
      @click="resetView"
      >重置</el-button
    >
  </section>
  <el-alert v-if="failed" :title="failed" type="warning" :closable="false" />
  <section v-if="logs" class="panel block">
    <el-table :data="rows" v-loading="busy" empty-text="此范围暂无调用">
      <el-table-column label="请求时间 / 编号" width="208"
        ><template #default="{ row }"
          ><b>{{ stamp(row.created_at) }}</b
          ><br /><el-button link type="primary" @click="inspect(row.request_id)"
            >{{ row.request_id.slice(0, 18) }}…</el-button
          ></template
        ></el-table-column
      >
      <el-table-column label="用户 / 渠道" min-width="125"
        ><template #default="{ row }"
          >{{ row.owner }}<br /><small>{{ title(row.channel) }} {{ row.key_prefix }}</small></template
        ></el-table-column
      >
      <el-table-column label="模型 / 接口" min-width="199"
        ><template #default="{ row }"
          >{{ row.model_id }}<br /><small>{{ row.endpoint }}</small></template
        ></el-table-column
      >
      <el-table-column label="状态 / HTTP" width="116"
        ><template #default="{ row }"
          ><el-tag :type="row.status === 'succeeded' ? 'success' : 'warning'">{{
            title(row.status)
          }}</el-tag>
          {{ row.status_code ?? '—' }}</template
        ></el-table-column
      >
      <el-table-column label="耗时 / TTFT (ms)" width="139"
        ><template #default="{ row }"
          >{{ num(row.latency_ms) }} / {{ num(row.ttft_ms) }}</template
        ></el-table-column
      >
      <el-table-column label="Token / 来源" width="122"
        ><template #default="{ row }"
          >{{ num(row.total_tokens) }} · {{ title(row.token_source) }}</template
        ></el-table-column
      >
      <el-table-column label="异常" prop="error_type" show-overflow-tooltip min-width="93" />
      <el-table-column fixed="right" width="70"
        ><template #default="{ row }"
          ><el-button link type="primary" @click="inspect(row.request_id)">详情</el-button></template
        ></el-table-column
      ></el-table
    >
    <div class="toolbar">
      <el-pagination
        :current-page="page"
        :total="total"
        :page-size="15"
        layout="total,prev,pager,next"
        @current-change="load"
      />
    </div>
  </section>
  <template v-else-if="current.from">
    <section class="panel block device facts">
      <div v-for="(v, k) in facts">
        <small>{{ k }}</small
        ><b>{{ v }}</b>
      </div>
    </section>
    <p class="hint">
      成功率按成功数 / 结算数计算。P95 取完整成功耗时明细，缺少样本时显示 —。排名按已知 Token，未知量单列。
    </p>
    <el-alert
      v-if="!summary.request_count"
      type="info"
      title="当前条件下暂无已结算调用"
      :closable="false"
    />
    <div class="charts">
      <Plot
        name="已知 Token 消耗"
        unit="Token"
        :labels="days.map((x) => x.date.slice(5))"
        :lines="{
          实际: days.map((x) => x.actual_tokens ?? null),
          估算: days.map((x) => x.estimated_tokens ?? null),
        }"
      />
      <Plot
        name="请求量与未知用量"
        unit="次"
        :labels="days.map((x) => x.date.slice(5))"
        :lines="{
          结算: days.map((x) => x.request_count ?? null),
          未知: days.map((x) => x.unknown_count ?? null),
        }"
      />
      <Plot
        v-for="(v, k) in {
          model: '模型调用量',
          user: '用户用量前十',
          key: 'Key 用量前十',
          channel: '渠道用量',
        }"
        :name="v"
        :unit="k === 'model' ? '次' : 'Token'"
        :labels="labels(k).slice(0, 10)"
        :lines="{ [v]: k === 'model' ? pick(k).map((x) => x.request_count) : numbers(k).slice(0, 10) }"
        :kind="['model', 'channel'].includes(k) ? 'pie' : 'bar'"
      />
      <Plot
        name="请求终态"
        unit="次"
        kind="pie"
        :labels="['成功', '失败', '超时', '断开']"
        :lines="{
          结果: [
            summary.success_count,
            summary.failed_count,
            summary.timeout_count,
            summary.disconnected_count,
          ],
        }"
      />
      <Plot
        name="已知用量构成"
        unit="Token"
        kind="pie"
        :labels="['实际', '估算']"
        :lines="{ 用量: [summary.actual_tokens, summary.estimated_tokens] }"
      />
    </div>
    <section class="panel block device">
      <h2>模型明细</h2>
      <el-table :data="pick('model')"
        ><el-table-column prop="group" label="模型" min-width="184" /><el-table-column
          label="输入 / 输出 Token"
          width="161"
          ><template #default="{ row }"
            >{{ row.group?.includes('reranker') ? num(row.known_tokens) : part(row, 'input') }} /
            {{ part(row, 'output') }}</template
          ></el-table-column
        >
        <el-table-column label="查询 / 文档 Token" width="161"
          ><template #default="{ row }"
            >{{ part(row, 'query') }} / {{ part(row, 'document') }}</template
          ></el-table-column
        >
        <el-table-column label="向量 / 评分文档" width="150"
          ><template #default="{ row }"
            >{{ num(row.vector_count) }} / {{ num(row.scored_document_count) }}</template
          ></el-table-column
        >
        <el-table-column label="平均 / TTFT / P95 (ms)" min-width="190"
          ><template #default="{ row }"
            >{{ num(row.average_ms) }} / {{ num(row.ttft_ms) }} / {{ num(row.p95_ms) }}</template
          ></el-table-column
        ></el-table
      >
      <p class="hint">重排显示已知总输入，查询和文档分项只展示独立计量值。</p>
    </section>
  </template>
  <el-drawer title="请求详情" :model-value="!!detail" @close="detail = null" size="min(500px,100vw)"
    ><dl v-if="detail" class="pairs">
      <template v-for="(label, k) in fields"
        ><dt>{{ label }}</dt>
        <dd>{{ k.endsWith('_at') ? stamp(detail[k]) : title(detail[k]) }}</dd></template
      >
    </dl></el-drawer
  >
</template>
