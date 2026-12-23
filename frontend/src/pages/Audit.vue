<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { ElMessage } from 'element-plus'
import { Refresh } from '@element-plus/icons-vue'
import { actions, api, roles, stamp } from '../api'

type Snapshot = Record<string, unknown>
interface AuditEntry {
  id: string | number
  created_at: string
  actor_name: string | null
  action: string
  target_type: string
  target_id: string
  request_id: string
  result: 'success' | 'failure'
  error_type: string | null
  before_data: Snapshot | null
  after_data: Snapshot | null
}

const targets: Record<string, string> = {
  user: '用户',
  session: '登录会话',
  settings: '系统设置',
  system_settings: '系统设置',
  model: '模型',
  api_key: 'API Key',
}

const labels: Record<string, string> = {
  count: '导入行数',
  rows: '导出行数',
  deleted: '清理行数',
  batch: '批次',
  cutoff: '截止时间',
  table: '数据表',
  frozen_key_count: '冻结数量',
  expires_at: '到期日',
  version: '版本',
  group_by: '分组',
  start: '起始',
  end: '截止',
  channel: '渠道',
  username: '用户名',
  display_name: '姓名',
  role: '角色',
  account_type: '账户类型',
  model_ids: '授权模型',
  disabled_at: '禁用时间',
  disabled: '已禁用',
  status: '状态',
  must_change_password: '需修改密码',
  daily_tokens: '每日 Token',
  monthly_tokens: '每月 Token',
  rpm: '每分钟请求数',
  max_concurrency: '最大并发',
  max_input_bytes: '输入字节上限',
  max_output_tokens: '输出 Token 上限',
  default_daily_tokens: '每日 Token 默认额度',
  default_monthly_tokens: '每月 Token 默认额度',
  default_rpm: '默认每分钟请求数',
  default_max_concurrency: '默认并发上限',
  default_max_input_bytes: '默认输入字节上限',
  default_max_output_tokens: '默认输出 Token 上限',
  global_max_concurrency: '全局并发上限',
  person_max_concurrency: '人员并发上限',
  service_max_concurrency: '服务并发上限',
  default_key_ttl_days: '新 Key 有效期（天）',
  request_timeout_seconds: '请求超时（秒）',
  log_retention_days: '请求明细保留期（天）',
  gpu_sample_interval_seconds: 'GPU 采样间隔（秒）',
}

const extra = ref<Record<string, string>>({})
const action = ref('')
const result = ref('')
const page = ref(1)
const size = ref(20)
const total = ref(0)
const rows = ref<AuditEntry[]>([])
const loading = ref(false)
const failed = ref(false)
const selected = ref<AuditEntry>()
const drawer = ref(false)
let latest = 0

async function load(nextPage = 1, pageSize = size.value) {
  const request = ++latest
  page.value = nextPage
  size.value = pageSize
  loading.value = true
  failed.value = false
  try {
    const { data } = await api.get<{ items: AuditEntry[]; total: number }>('/admin/audit-logs', {
      params: {
        ...Object.fromEntries(
          Object.entries(extra.value)
            .filter(([, v]) => v)
            .map(([k, v]) => [k, k === 'from' || k === 'to' ? v + ':00+08:00' : v]),
        ),
        action: action.value || undefined,
        result: result.value || undefined,
        page: nextPage,
        page_size: pageSize,
      },
    })
    if (request !== latest) return
    rows.value = data.items
    total.value = data.total
  } catch (error) {
    if (request !== latest) return
    rows.value = []
    total.value = 0
    failed.value = true
    ElMessage.error(error instanceof Error ? error.message : '审计记录加载失败')
  } finally {
    if (request === latest) loading.value = false
  }
}

function actor(row: AuditEntry) {
  return row.actor_name || (row.action === 'admin.bootstrap' ? '系统' : '未识别')
}

function showDetails(row: AuditEntry) {
  selected.value = row
  drawer.value = true
}

// Only display known audit fields. Never dump raw snapshots or nested objects.
function fieldValue(data: Snapshot | null, key: string) {
  if (!data) return '—'
  const quota = data.quota as Snapshot | undefined
  const value = Object.hasOwn(data, key) ? data[key] : quota?.[key]
  if (value === null) return quota && Object.hasOwn(quota, key) ? '继承默认值' : '未设置'
  if (typeof value === 'boolean') return value ? '是' : '否'
  if (typeof value === 'number') return value.toLocaleString('zh-CN')
  if (key === 'model_ids' && Array.isArray(value)) {
    return value.filter((item) => typeof item === 'string').join('、') || '无授权'
  }
  if (typeof value !== 'string') return '—'
  if (key === 'role') return roles[value] ?? value
  if (key === 'account_type') return value === 'person' ? '人员' : '服务'
  if (key === 'disabled_at') return stamp(value)
  if (key === 'status') return value === 'disabled' ? '已禁用' : value === 'active' ? '启用' : value
  return value
}

const comparison = computed(() => {
  const item = selected.value
  if (!item) return []
  return Object.entries(labels)
    .map(([key, label]) => ({
      label,
      before: fieldValue(item.before_data, key),
      after: fieldValue(item.after_data, key),
    }))
    .filter((change) => change.before !== change.after)
})

onMounted(() => load())
function resetView() {
  extra.value = {}
  action.value = ''
  result.value = ''
  void load()
}
</script>

<template>
  <div class="page-head">
    <div>
      <h1>操作审计</h1>
      <p>查询登录、账号权限和系统设置的变更记录。</p>
    </div>
    <el-button :icon="Refresh" :loading="loading" @click="load(page)">刷新</el-button>
  </div>
  <section class="panel">
    <div class="toolbar audit-filters report-filters">
      <el-input
        v-for="(v, k) in { actor_id: '操作人 ID', target_id: '对象 ID', request_id: '请求编号' }"
        :placeholder="v"
        v-model="extra[k]"
        clearable
      />
      <input type="datetime-local" aria-label="起始时间" v-model="extra.from" />至<input
        type="datetime-local"
        aria-label="结束时间"
        v-model="extra.to"
      /><el-button @click="load()">查询</el-button>
      <el-select
        v-model="action"
        clearable
        filterable
        placeholder="全部操作"
        aria-label="操作类型"
        style="width: 220px"
        @change="load()"
      >
        <el-option v-for="(label, code) in actions" :key="code" :value="code" :label="label" />
      </el-select>
      <el-radio-group v-model="result" aria-label="操作结果" @change="load()">
        <el-radio-button value="">全部</el-radio-button>
        <el-radio-button value="success">成功</el-radio-button>
        <el-radio-button value="failure">失败</el-radio-button>
      </el-radio-group>
      <el-button
        v-if="action || result || Object.keys(extra).length"
        link
        type="primary"
        @click="resetView"
      >
        清除筛选
      </el-button>
    </div>
    <el-table v-loading="loading" :data="rows" row-key="id">
      <el-table-column label="操作时间" width="186">
        <template #default="{ row }">{{ stamp(row.created_at) }}</template>
      </el-table-column>
      <el-table-column label="操作人" min-width="110" show-overflow-tooltip>
        <template #default="{ row }">{{ actor(row) }}</template>
      </el-table-column>
      <el-table-column label="操作" min-width="130">
        <template #default="{ row }">{{ actions[row.action] ?? row.action }}</template>
      </el-table-column>
      <el-table-column label="操作对象" min-width="160" show-overflow-tooltip>
        <template #default="{ row }">
          {{ targets[row.target_type] ?? row.target_type }}
          <span class="target-id">{{ row.target_id }}</span>
        </template>
      </el-table-column>
      <el-table-column label="结果" width="88">
        <template #default="{ row }">
          <el-tag :type="row.result === 'success' ? 'success' : 'danger'" size="small" effect="light">
            {{ row.result === 'success' ? '成功' : '失败' }}
          </el-tag>
        </template>
      </el-table-column>
      <el-table-column label="详情" width="80" fixed="right">
        <template #default="{ row }">
          <el-button link type="primary" @click="showDetails(row)">查看</el-button>
        </template>
      </el-table-column>
      <template #empty>
        <span v-if="failed"
          >加载失败 <el-button link type="primary" @click="load(page)">重试</el-button></span
        >
        <span v-else-if="!loading">{{ action || result ? '没有符合筛选条件的记录' : '暂无审计记录' }}</span>
      </template>
    </el-table>
    <div v-if="total" class="pager">
      <el-pagination
        :current-page="page"
        :page-size="size"
        :page-sizes="[10, 20, 50]"
        :total="total"
        layout="total, sizes, prev, pager, next"
        :pager-count="5"
        @size-change="load(1, $event)"
        @current-change="load($event)"
      />
    </div>
  </section>

  <el-drawer v-model="drawer" title="审计详情" size="min(600px, 100%)" destroy-on-close>
    <template v-if="selected">
      <div class="summary">
        <strong>{{ actions[selected.action] ?? selected.action }}</strong>
        <el-tag :type="selected.result === 'success' ? 'success' : 'danger'">
          {{ selected.result === 'success' ? '成功' : '失败' }}
        </el-tag>
      </div>
      <dl>
        <dt>操作时间</dt>
        <dd>{{ stamp(selected.created_at) }}</dd>
        <dt>操作人</dt>
        <dd>{{ actor(selected) }}</dd>
        <dt>对象类型</dt>
        <dd>{{ targets[selected.target_type] ?? selected.target_type }}</dd>
        <dt>对象编号</dt>
        <dd>{{ selected.target_id }}</dd>
        <dt>请求编号</dt>
        <dd>{{ selected.request_id }}</dd>
        <template v-if="selected.error_type">
          <dt>错误类型</dt>
          <dd>{{ selected.error_type }}</dd>
        </template>
      </dl>
      <h3>变更对比</h3>
      <el-table :data="comparison" empty-text="本次操作没有可展示的字段变更" border>
        <el-table-column prop="label" min-width="120" label="字段" />
        <el-table-column prop="before" min-width="115" label="变更前" />
        <el-table-column prop="after" min-width="115" label="变更后" />
      </el-table>
    </template>
  </el-drawer>
</template>

<style scoped>
.audit-filters {
  flex-wrap: wrap;
  align-items: center;
}
.target-id {
  color: var(--el-text-color-secondary);
  margin-left: 6px;
  font-size: 13px;
}
.pager {
  display: flex;
  justify-content: flex-end;
  padding: 18px 20px;
  overflow: auto;
}
.summary {
  display: flex;
  align-items: center;
  gap: 12px;
  font-size: 18px;
}
dl {
  display: grid;
  grid-template-columns: 78px minmax(0, 1fr);
  gap: 14px 12px;
  margin: 24px 0 30px;
}
dt {
  color: var(--el-text-color-secondary);
}
dd {
  margin: 0;
  overflow-wrap: anywhere;
}
h3 {
  font-size: 16px;
  margin: 0 0 14px;
}
</style>
