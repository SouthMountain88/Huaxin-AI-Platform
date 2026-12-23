<script setup lang="ts">
import { modelName } from '../modelName'
import { computed, onMounted, ref, onBeforeUnmount } from 'vue'
import { useRoute } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'
import { Plus } from '@element-plus/icons-vue'
import { copyText } from '../copy'
import { api, stamp } from '../api'

type Owner = { id: string; username: string; display_name: string; model_ids: string[] }
const caps: Record<string, string> = {
  daily_tokens: '日 Token',
  monthly_tokens: '月 Token',
  rpm: 'RPM',
  max_concurrency: '并发',
  max_input_bytes: '输入字节',
  max_output_tokens: '输出 Token',
}
const quota = ref<Record<string, number | null>>({})
const loading = ref(false)
type KeyRow = {
  owner: string
  username: string
  account_type: string
  quota: Record<string, number | null>
  effective_quota: Record<string, number>
  frozen_at: string
  disabled_at: string
  deleted_at: string
  known_tokens: string
  id: string
  user_id: string
  name: string
  key_prefix: string
  model_ids: string[]
  effective_model_ids: string[]
  expires_at: string
  status: string
  version: number
  created_at: string
  last_used_at: string
  request_count: string
}
const admin = useRoute().path.startsWith('/admin/')
const base = (admin ? '/admin' : '/me') + '/api-keys'
const states: Record<string, string> = {
  active: '可用',
  expired: '已过期',
  disabled: '已禁用',
  deleted: '已删除',
  frozen: '已冻结',
}
const list = ref<KeyRow[]>([]),
  owners = ref<Owner[]>([])
const page = ref(1),
  total = ref(0),
  status = ref(''),
  query = ref(''),
  busy = ref(false)
const editing = ref<KeyRow>(),
  details = ref<KeyRow>(),
  show = ref(false)
const selected = ref(''),
  models = ref<string[]>([]),
  name = ref(''),
  expiry = ref(''),
  secret = ref('')
const owner = computed(() => owners.value.find((o) => o.id === selected.value))
const life = new AbortController()
let mounted = true
onBeforeUnmount(() => {
  life.abort()
  mounted = false
  secret.value = ''
})
function error(e: unknown) {
  if (mounted) ElMessage.error((e as Error).message)
}
async function load(first = false) {
  loading.value = true
  if (!mounted) return
  if (first) page.value = 1
  try {
    const { data } = await api.get(base, {
      signal: life.signal,
      params: {
        page: page.value,
        page_size: 15,
        status: status.value || undefined,
        q: query.value || undefined,
      },
    })
    list.value = data.items
    total.value = data.total
  } catch (e) {
    error(e)
  } finally {
    loading.value = false
  }
}
async function search(q: string) {
  try {
    owners.value = (
      await api.get('/admin/users', { signal: life.signal, params: { q, status: 'active' } })
    ).data.items
  } catch (e) {
    error(e)
  }
}
async function open(row?: KeyRow) {
  name.value = row?.name || ''
  editing.value = row
  quota.value = { ...row?.quota }
  selected.value = row?.user_id || ''
  models.value = [...(row?.model_ids || [])]
  expiry.value = ''
  try {
    if (!admin || row) {
      const { data } = await api.get(admin ? '/admin/users/' + row?.user_id : '/me', {
        signal: life.signal,
      })
      owners.value = [data]
      selected.value = data.id
      models.value = models.value.filter((m) => data.model_ids.includes(m))
    } else await search('')
    show.value = true
  } catch (e) {
    error(e)
  }
}
async function inspect(row: KeyRow) {
  try {
    details.value = (await api.get(base + '/' + row.id, { signal: life.signal })).data
  } catch (e) {
    error(e)
  }
}
const version = (row: KeyRow) => ({ headers: { 'If-Match': String(row.version) } })
async function save() {
  if (busy.value || !name.value.trim() || !models.value.length || !selected.value)
    return ElMessage.warning('请填写名称并选择持有人和授权模型')
  busy.value = true
  try {
    const entries = Object.entries(quota.value).map(([k, v]) => [k, v ? Number(v) : null])
    const body = {
      model_ids: models.value,
      ...(admin ? { quota: Object.fromEntries(entries) } : {}),
      ...(admin && expiry.value ? { expires_at: new Date(expiry.value).toISOString() } : {}),
    }
    const row = editing.value
    if (row) {
      await api.patch(base + '/' + row.id, body, version(row))
      ElMessage.success('密钥授权已更新')
    } else {
      const { data } = await api.post(base, {
        ...body,
        name: name.value.trim(),
        ...(admin ? { user_id: selected.value } : {}),
      })
      if (mounted) secret.value = data.secret
    }
    show.value = false
    await load(true)
  } catch (e) {
    error(e)
  } finally {
    busy.value = false
  }
}
async function mutate(row: KeyRow, action: string) {
  const path = base + '/' + row.id
  const label = action === 'disable' ? '禁用' : '删除'
  try {
    if (action === 'unfreeze') {
      const { value } = await ElMessageBox.prompt(
        '将恢复该 Key 的现有授权，请填写原因，切勿输入凭据。',
        '单独解冻 ' + row.key_prefix,
        { inputValidator: (v) => !!v?.trim() },
      )
      await api.post(path + '/unfreeze', { reason: value }, version(row))
    } else {
      await ElMessageBox.confirm(
        '确认' + label + ' ' + row.key_prefix + '？此操作不能恢复，历史记录会保留。',
        label + ' Key',
        { confirmButtonText: '确认' + label, type: 'warning' },
      )
      if (action === 'delete') await api.delete(path, version(row))
      else await api.post(path + '/disable', undefined, version(row))
    }
    await load()
  } catch (e) {
    if (e instanceof Error) error(e)
  }
}
onMounted(() => load())
function modelList(ids:string[]) {
  return (admin ? ids : ids.map(id=>modelName(id))).join('、')
}
</script>
<template>
  <div class="page-head">
    <div>
      <h1>{{ admin ? 'API Key 管理' : '我的 API Key' }}</h1>
      <p>按模型分配访问权限，完整密钥只在签发成功时显示一次。</p>
    </div>
    <el-button type="primary" :icon="Plus" @click="open()">{{ admin ? '代为签发' : '创建 Key' }}</el-button>
  </div>
  <section class="panel">
    <form class="toolbar" @submit.prevent="load(true)">
      <el-input
        v-model="query"
        clearable
        placeholder="名称或短前缀"
        style="width: 225px"
        @clear="load(true)"
      />
      <el-select
        v-model="status"
        clearable
        placeholder="全部状态"
        style="width: 150px"
        @change="load(true)"
      >
        <el-option v-for="(label, k) in states" :key="k" :label="label" :value="k" />
      </el-select>
      <el-button native-type="submit">查询</el-button>
    </form>
    <el-table v-loading="loading" :data="list" empty-text="暂无匹配的密钥">
      <el-table-column prop="name" label="名称" min-width="130" show-overflow-tooltip />
      <el-table-column prop="key_prefix" label="短前缀" min-width="128" />
      <el-table-column v-if="admin" label="持有人" min-width="125"
        ><template #default="{ row }"
          >{{ row.owner }}<br /><small
            >{{ row.account_type === 'person' ? '人员' : '服务' }} · {{ row.username }}</small
          ></template
        ></el-table-column
      >
      <el-table-column prop="known_tokens" label="已知 Token" width="107"
        ><template #default="{ row }">{{ row.known_tokens ?? '—' }}</template></el-table-column
      >
      <el-table-column label="模型授权" min-width="170"
        ><template #default="{ row }">{{
          modelList(row.effective_model_ids) || '无'
        }}</template></el-table-column
      >
      <el-table-column label="状态" width="94"
        ><template #default="{ row }"
          ><el-tag :type="row.status === 'active' ? 'success' : 'info'">{{
            states[row.status]
          }}</el-tag></template
        ></el-table-column
      >
      <el-table-column label="到期时间（上海）" min-width="177"
        ><template #default="{ row }">{{ stamp(row.expires_at) }}</template></el-table-column
      >
      <el-table-column label="操作" fixed="right" :width="admin ? 210 : 164"
        ><template #default="{ row }">
          <el-button link type="primary" @click="inspect(row)">详情</el-button>
          <el-button v-if="admin && row.status === 'active'" link type="primary" @click="open(row)"
            >编辑</el-button
          >
          <el-button
            v-if="admin && row.status === 'frozen'"
            link
            type="primary"
            @click="mutate(row, 'unfreeze')"
            >解冻</el-button
          >
          <el-button
            v-if="['active', 'frozen'].includes(row.status)"
            link
            type="danger"
            @click="mutate(row, 'disable')"
            >禁用</el-button
          >
          <el-button v-if="row.status !== 'deleted'" link @click="mutate(row, 'delete')">删除</el-button>
        </template></el-table-column
      >
    </el-table>
    <div class="toolbar">
      <el-pagination
        v-model:current-page="page"
        :total="total"
        :page-size="15"
        layout="total,prev,pager,next"
        @current-change="load()"
      />
    </div>
  </section>
  <el-dialog v-model="show" :title="editing ? '更新授权' : '签发 API Key'" width="480px">
    <el-form label-position="top">
      <el-form-item v-if="admin && !editing" label="持有人">
        <el-select
          v-model="selected"
          placeholder="搜索姓名或账号"
          filterable
          remote
          :remote-method="search"
          @change="models = []"
        >
          <el-option
            v-for="o in owners"
            :key="o.id"
            :label="o.display_name + ' · ' + o.username"
            :value="o.id"
          />
        </el-select>
      </el-form-item>
      <el-form-item label="密钥名称"
        ><el-input id="keyname" v-model="name" maxlength="128" :disabled="!!editing"
      /></el-form-item>
      <el-form-item label="授权模型">
        <el-checkbox-group v-model="models"
          ><el-checkbox v-for="m in owner?.model_ids" :key="m" :value="m">{{
            admin ? m : modelName(m)
          }}</el-checkbox></el-checkbox-group
        >
        <span v-if="owner && !owner.model_ids.length">账号尚未获模型授权，请先联系管理员。</span>
      </el-form-item>
      <el-form-item v-if="admin" label="到期时间（浏览器本地时间）"
        ><input type="datetime-local" v-model="expiry"
      /></el-form-item>
      <div
        v-if="admin"
        class="report-filters"
        style="display: grid; grid-template-columns: 1fr 1fr; gap: 9px"
      >
        <label v-for="(v, k) in caps"
          >{{ v }}<br /><input type="number" min="1" v-model="quota[k]" placeholder="继承默认"
        /></label>
      </div>
      <p class="hint">
        {{ editing ? '不填日期则保留现有到期时间。' : '未指定到期日时使用系统默认期限。' }}
      </p>
    </el-form>
    <template #footer
      ><el-button @click="show = false">取消</el-button
      ><el-button type="primary" :loading="busy" @click="save">{{
        editing ? '保存授权' : '确认签发'
      }}</el-button></template
    >
  </el-dialog>
  <el-dialog
    :model-value="!!secret"
    title="密钥仅显示一次"
    destroy-on-close
    :close-on-click-modal="false"
    width="480px"
    @close="secret = ''"
  >
    <p>请立即保存到安全位置。关闭后无法找回，请勿发送到聊天或工单。</p>
    <code v-if="secret" id="secret">{{ secret }}</code>
    <template #footer
      ><el-button @click="copyText(secret)">复制完整 Key</el-button
      ><el-button type="primary" @click="secret = ''">我已保存</el-button></template
    >
  </el-dialog>
  <el-dialog :model-value="!!details" title="密钥详情" width="500px" @close="details = undefined">
    <el-descriptions v-if="details" :column="1" border>
      <el-descriptions-item label="名称">{{ details.name }}</el-descriptions-item>
      <el-descriptions-item label="持有人"
        >{{ details.owner }} · {{ details.username }}</el-descriptions-item
      >
      <el-descriptions-item label="状态"
        >{{ states[details.status] }} · 到期 {{ stamp(details.expires_at) }}</el-descriptions-item
      >
      <el-descriptions-item label="签发时间">{{ stamp(details.created_at) }}</el-descriptions-item>
      <el-descriptions-item label="最近使用">{{ stamp(details.last_used_at) }}</el-descriptions-item>
      <el-descriptions-item label="已结算请求">{{ details.request_count }}</el-descriptions-item>
      <el-descriptions-item label="冻结 / 禁用 / 删除">{{
        [details.frozen_at, details.disabled_at, details.deleted_at].map(stamp).join(' / ')
      }}</el-descriptions-item>
      <el-descriptions-item label="Key 限制"
        ><p v-for="(v, k) in caps">{{ v }}　{{ details.effective_quota[k] }}</p></el-descriptions-item
      >
      <el-descriptions-item label="授权模型">{{
        modelList(admin ? details.model_ids : details.effective_model_ids) || '无'
      }}</el-descriptions-item>
    </el-descriptions>
  </el-dialog>
</template>
<style scoped>
#secret {
  display: block;
  user-select: all;
  overflow-wrap: anywhere;
  padding: 14px;
  border-radius: 8px;
  background: var(--canvas);
  margin: 16px 0;
}
input {
  border: 1px solid var(--line);
  padding: 8px;
  border-radius: 6px;
  color: var(--ink);
}
</style>
