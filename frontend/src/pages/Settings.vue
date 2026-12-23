<script setup lang="ts">
import { computed, onMounted, reactive, ref } from 'vue'
import { ElMessage } from 'element-plus'
import { Refresh } from '@element-plus/icons-vue'
import { usePoll } from '../console'
const { data: observed } = usePoll('/admin/dashboard', 15000)
import { api } from '../api'

// This list controls both the form and the PATCH payload. Server metadata stays read-only.
const sections = [
  {
    title: '默认用量限制',
    note: '用户和 Key 未单独配置的项目使用这些默认值。日、月 Token 额度为软限制。',
    fields: [
      { key: 'default_daily_tokens', label: '每日额度', unit: 'Token', max: 1e12 },
      { key: 'default_monthly_tokens', label: '每月额度', unit: 'Token', max: 1e12 },
      { key: 'default_rpm', label: '每分钟请求上限', unit: '次', max: 1e6 },
      { key: 'default_max_concurrency', label: '单账号并发上限', unit: '路', max: 1e6 },
      { key: 'default_max_input_bytes', label: '单次输入上限', unit: '字节', max: 1e12 },
      { key: 'default_max_output_tokens', label: '单次生成上限', unit: 'Token', max: 1e6 },
    ],
  },
  {
    title: '共享并发预算',
    note: '人员与服务分别限制并发，所有调用共同受全局上限约束。',
    fields: [
      { key: 'global_max_concurrency', label: '全局并发上限', unit: '路', max: 1e6 },
      { key: 'person_max_concurrency', label: '人员并发上限', unit: '路', max: 1e6 },
      { key: 'service_max_concurrency', label: '服务并发上限', unit: '路', max: 1e6 },
    ],
  },
  {
    title: '凭据与运行设置',
    note: '新有效期只适用于后续签发的 Key。模型总时限取配置与模型上限中的较小值。缩短保留期不会立即删除历史明细。',
    fields: [
      { key: 'default_key_ttl_days', label: '新 Key 默认有效期', unit: '天', max: 3650 },
      { key: 'request_timeout_seconds', label: '请求超时', unit: '秒', max: 3600 },
      {
        key: 'gpu_sample_interval_seconds',
        label: 'GPU 采样周期（5、10、15、30、60）',
        unit: '秒',
        max: 60,
      },
      { key: 'log_retention_days', label: '请求明细保留期', unit: '天', max: 3650 },
    ],
  },
] as const

type Field = (typeof sections)[number]['fields'][number]
type Key = Field['key']
type Settings = Record<Key, number> & { version: number; gpu_sample_interval_seconds: number }
const fields = sections.flatMap<Field>((section) => section.fields)
const original = ref<Settings>()
const draft = reactive<Partial<Record<Key, string>>>({})
const loading = ref(false)
const saving = ref(false)
const conflict = ref(false)
const reviewing = ref(false)
const loadError = ref('')

const changed = computed(() =>
  fields.filter((field) => original.value && draft[field.key] !== String(original.value[field.key])),
)
const errors = computed(() => {
  const issues: Partial<Record<Key, string>> = {}
  for (const field of fields) {
    const value = draft[field.key] ?? ''
    if (!/^[1-9]\d*$/.test(value) || Number(value) > field.max) {
      issues[field.key] = '请输入 1 至 ' + field.max.toLocaleString('zh-CN') + ' 的整数'
    }
  }
  if (![5, 10, 15, 30, 60].includes(Number(draft.gpu_sample_interval_seconds)))
    issues.gpu_sample_interval_seconds = '请选择支持的采样周期'
  if (Number(draft.default_daily_tokens) > Number(draft.default_monthly_tokens))
    issues.default_daily_tokens = '日额度不能大于月额度'
  const globalLimit = Number(draft.global_max_concurrency)
  for (const key of ['person_max_concurrency', 'service_max_concurrency'] as const) {
    if (!issues[key] && !issues.global_max_concurrency && Number(draft[key]) > globalLimit) {
      issues[key] = '不能超过全局并发上限'
    }
  }
  if (
    !issues.default_max_concurrency &&
    !issues.person_max_concurrency &&
    Number(draft.default_max_concurrency) > Number(draft.person_max_concurrency)
  ) {
    issues.default_max_concurrency = '不能超过人员并发上限'
  }
  return issues
})
const canSave = computed(
  () =>
    changed.value.length > 0 &&
    !Object.keys(errors.value).length &&
    !loading.value &&
    !saving.value &&
    !conflict.value,
)

function applySnapshot(data: Settings, keepEdits = false) {
  const edited = new Set(keepEdits ? changed.value.map((field) => field.key) : [])
  original.value = data
  for (const field of fields) {
    if (!edited.has(field.key)) draft[field.key] = String(data[field.key])
  }
}

async function load() {
  if (loading.value || saving.value) return
  loading.value = true
  loadError.value = ''
  try {
    const { data } = await api.get<Settings>('/admin/settings')
    applySnapshot(data, conflict.value)
    if (conflict.value) {
      conflict.value = false
      ElMessage.info(changed.value.length ? '已保留你的修改，请重新核对差异' : '最新设置已包含你的修改')
    }
  } catch (error) {
    loadError.value = error instanceof Error ? error.message : '设置加载失败'
    ElMessage.error(loadError.value)
  } finally {
    loading.value = false
  }
}

async function save() {
  if (!canSave.value || !original.value) return
  const changes: Partial<Record<Key, number>> = {}
  for (const { key } of changed.value) changes[key] = Number(draft[key])
  saving.value = true
  try {
    const { data } = await api.patch<Settings>('/admin/settings', changes, {
      headers: { 'If-Match': String(original.value.version) },
    })
    applySnapshot(data)
    ElMessage.success('系统设置已保存')
  } catch (error) {
    const response = error as { response?: { status: number }; status?: number }
    conflict.value = (response.response?.status ?? response.status) === 412
    ElMessage.error(error instanceof Error ? error.message : '设置保存失败')
  } finally {
    saving.value = false
    reviewing.value = false
  }
}

onMounted(load)
</script>

<template>
  <div class="page-head">
    <div>
      <h1>系统设置</h1>
      <p>管理平台默认限额和运行参数。开发测试策略，修改后由各进程分批读取。</p>
    </div>
    <div v-if="original" class="buttons">
      <el-button
        v-if="changed.length"
        :disabled="saving || loading || conflict"
        @click="applySnapshot(original)"
        >撤销更改</el-button
      >
      <el-button v-else :icon="Refresh" :loading="loading" @click="load">刷新</el-button>
      <el-button type="primary" :disabled="!canSave" @click="reviewing = true">保存更改</el-button>
    </div>
  </div>
  <div v-loading="loading" class="settings">
    <el-alert
      v-if="conflict"
      title="设置版本已更新，本次修改未提交"
      type="warning"
      :closable="false"
      show-icon
    >
      <p>载入最新版本后，将保留你改过的字段。请核对新旧值后再保存。</p>
      <el-button size="small" :disabled="loading" @click="load">载入最新版本</el-button>
    </el-alert>
    <el-alert v-else-if="loadError" :title="loadError" type="error" :closable="false" show-icon>
      <el-button link type="primary" @click="load">重新加载</el-button>
    </el-alert>
    <template v-if="original">
      <section v-for="section in sections" :key="section.title" class="panel settings-section">
        <h2>{{ section.title }}</h2>
        <p>{{ section.note }}</p>
        <div class="fields">
          <div v-for="field in section.fields" :key="field.key" class="field">
            <label :for="field.key">
              {{ field.label }}
              <small v-if="changed.includes(field)">已修改</small>
            </label>
            <el-input
              :id="field.key"
              v-model="draft[field.key]"
              inputmode="numeric"
              :class="{ invalid: errors[field.key] }"
              :aria-invalid="!!errors[field.key]"
              :disabled="loading || saving || conflict"
            >
              <template #append>{{ field.unit }}</template>
            </el-input>
            <span v-if="errors[field.key]" class="error" role="alert">{{ errors[field.key] }}</span>
          </div>
        </div>
      </section>
      <div class="metadata">
        <router-link to="/admin/models">单模型并发设置</router-link
        ><span
          >采集器版本 {{ observed?.monitor.version ?? '待观测' }} · 网关最近准入版本
          {{ observed?.monitor.gateway?.versions?.settings ?? '待观测' }}</span
        >
        <span>当前版本 {{ original.version }}</span>
      </div>
    </template>
  </div>

  <el-dialog
    v-model="reviewing"
    title="确认设置变更"
    width="min(580px, 92vw)"
    :close-on-click-modal="false"
    :close-on-press-escape="!saving"
    :show-close="!saving"
  >
    <template v-if="original">
      <p class="review-note">将更新以下 {{ changed.length }} 项设置，变更会写入操作审计。</p>
      <el-table :data="changed" max-height="380">
        <el-table-column prop="label" label="设置项" min-width="135" />
        <el-table-column label="当前值" min-width="100">
          <template #default="{ row }: { row: Field }">{{ original[row.key] }} {{ row.unit }}</template>
        </el-table-column>
        <el-table-column label="新值" min-width="100">
          <template #default="{ row }: { row: Field }">
            <strong>{{ draft[row.key] }} {{ row.unit }}</strong>
          </template>
        </el-table-column>
      </el-table>
    </template>
    <template #footer>
      <el-button :disabled="saving" @click="reviewing = false">取消</el-button>
      <el-button type="primary" :disabled="!canSave" :loading="saving" @click="save">确认保存</el-button>
    </template>
  </el-dialog>
</template>

<style scoped>
.buttons,
.metadata {
  display: flex;
  align-items: center;
}
.settings {
  display: grid;
  gap: 16px;
  min-height: 160px;
}
.settings-section {
  padding: 20px 24px 24px;
}
.settings-section h2 {
  margin: 0;
  font-size: 16px;
  font-weight: 600;
}
.settings-section p {
  margin: 6px 0 18px;
  color: var(--el-text-color-secondary);
  font-size: 13px;
}
.fields {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 18px 28px;
}
.field label {
  display: block;
  font-size: 14px;
  margin-bottom: 8px;
}
.field small {
  margin-left: 6px;
}
.field small,
strong {
  color: var(--el-color-primary);
}
.invalid :deep(.el-input__wrapper) {
  box-shadow: 0 0 0 1px var(--el-color-danger) inset;
}
.error {
  display: block;
  margin-top: 6px;
  color: var(--el-color-danger);
  font-size: 12px;
}
.metadata {
  gap: 16px;
  justify-content: space-between;
  color: var(--el-text-color-secondary);
  font-size: 13px;
}
.review-note {
  margin: 0 0 14px;
}
@media (max-width: 980px) {
  .fields {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
}
@media (max-width: 640px) {
  .fields {
    grid-template-columns: 1fr;
  }
  .page-head {
    align-items: flex-start;
    flex-direction: column;
    gap: 12px;
  }
}
</style>
