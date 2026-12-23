<script setup lang="ts">
import { computed, onMounted, reactive, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'
import { Plus, Search } from '@element-plus/icons-vue'
import RegistrationReview from '../RegistrationReview.vue'
import Bulk from '../Bulk.vue'
import UserUsage from '../UserUsage.vue'
import { api, roles, stamp } from '../api'

const limits = [
  { key: 'daily_tokens', label: '每日 Token', max: 1e12 },
  { key: 'monthly_tokens', label: '每月 Token', max: 1e12 },
  { key: 'rpm', label: '每分钟请求数', max: 1e6 },
  { key: 'max_concurrency', label: '最大并发数', max: 1e6 },
  { key: 'max_input_bytes', label: '单次输入字节数', max: 1e12 },
  { key: 'max_output_tokens', label: '单次输出 Token', max: 1e6 },
] as const
type Limit = (typeof limits)[number]['key']
type Quota = Partial<Record<Limit, number | null>>

interface User {
  id: string
  username: string
  display_name: string
  role: string | null
  account_type: 'person' | 'service'
  disabled_at: string | null
  created_at: string
  updated_at: string
  model_ids: string[]
  version: number
  must_change_password: boolean
  active_key_count?: number
  quota?: Quota
  effective_quota?: Quota
}
interface Model {
  model_id: string
  display_name: string
}
type Mode = 'create' | 'detail' | 'edit'

const route = useRoute()
const router = useRouter()
const keyword = ref('')
const role = ref('')
const status = ref(
  route.query.status === 'active' || route.query.status === 'disabled' ? route.query.status : '',
)
const page = ref(1)
const pageSize = ref(10)
const total = ref(0)
const users = ref<User[]>([])
const models = ref<Model[]>([])
const loading = ref(false)
const listError = ref('')
const modelError = ref(false)
const busy = ref(false)
let listRequest = 0
let detailRequest = 0

function message(error: unknown) {
  return error instanceof Error ? error.message : '操作失败，请稍后重试'
}

async function loadUsers(): Promise<void> {
  const request = ++listRequest
  loading.value = true
  listError.value = ''
  try {
    const { data } = await api.get<{ items: User[]; total: number }>('/admin/users', {
      params: {
        page: page.value,
        page_size: pageSize.value,
        q: keyword.value.trim() || undefined,
        role: role.value || undefined,
        status: status.value || undefined,
      },
    })
    if (request !== listRequest) return
    total.value = data.total
    if (!data.items.length && data.total > 0 && (page.value - 1) * pageSize.value >= data.total) {
      page.value = Math.ceil(data.total / pageSize.value)
      return loadUsers()
    }
    users.value = data.items
  } catch (error) {
    if (request !== listRequest) return
    users.value = []
    total.value = 0
    listError.value = message(error)
    ElMessage.error(listError.value)
  } finally {
    if (request === listRequest) loading.value = false
  }
}

function search() {
  page.value = 1
  void loadUsers()
}

function filterRole(value: string) {
  if ((route.query.role || '') === (value || '')) return search()
  void router.replace({ query: { ...route.query, role: value || undefined } })
}

function clearFilters() {
  keyword.value = ''
  status.value = ''
  if (route.query.status || route.query.role) void router.replace({ query: {} })
  else search()
}

watch(
  () => route.query.role,
  (value) => {
    role.value = typeof value === 'string' && Object.hasOwn(roles, value) ? value : ''
    search()
  },
  { immediate: true },
)

async function loadModels() {
  modelError.value = false
  try {
    const { data } = await api.get<{ items: Model[] }>('/admin/models')
    models.value = data.items
  } catch (error) {
    modelError.value = true
    ElMessage.error(message(error))
  }
}
onMounted(loadModels)

function modelName(id: string) {
  return models.value.find((model) => model.model_id === id)?.display_name || id
}

function roleName(user: User) {
  return user.role ? roles[user.role] : '服务账号'
}

function version(user: User) {
  return { headers: { 'If-Match': String(user.version) } }
}

const mode = ref<Mode>('detail')
const drawer = ref(false)
const loadingDetail = ref(false)
const current = ref<User | null>(null)
const form = reactive({ username: '', display_name: '', role: 'employee', model_ids: [] as string[] })
const grantable = computed(() =>
  models.value.filter((m) => form.role !== 'employee' || m.model_id === 'qwen3.8-27b'),
)
watch(
  () => form.role,
  (role) => {
    if (role === 'employee') form.model_ids = form.model_ids.filter((mid) => mid === 'qwen3.8-27b')
  },
)
const quotaInputs = reactive<Partial<Record<Limit, string>>>({})
const temporary = ref('')
const title = computed(() => ({ create: '新建用户', detail: '用户详情', edit: '编辑用户' })[mode.value])

async function openUser(next: Mode, row?: User) {
  const request = ++detailRequest
  mode.value = next
  current.value = null
  temporary.value = ''
  for (const { key } of limits) quotaInputs[key] = ''
  Object.assign(form, { username: '', display_name: '', role: 'employee', model_ids: [] })
  drawer.value = true
  loadingDetail.value = !!row
  if (!row) return
  try {
    const { data } = await api.get<User>('/admin/users/' + row.id)
    if (request !== detailRequest) return
    current.value = data
    for (const { key } of limits) quotaInputs[key] = String(data.quota?.[key] ?? '')
    Object.assign(form, {
      username: data.username,
      display_name: data.display_name,
      role: data.role || '',
      model_ids: [...data.model_ids],
    })
  } catch (error) {
    if (request !== detailRequest) return
    drawer.value = false
    ElMessage.error(message(error))
  } finally {
    if (request === detailRequest) loadingDetail.value = false
  }
}

function closeUser() {
  detailRequest++
  temporary.value = ''
}

function checkPassword(value: string) {
  const length = Array.from(value).length
  if (!value.trim()) {
    ElMessage.warning('请输入临时密码，不能全部为空格')
    return false
  }
  if (length >= 12 && length <= 128) return true
  ElMessage.warning('临时密码长度应为 12 至 128 个字符')
  return false
}

function quotaHint(key: Limit) {
  const user = current.value
  const inherited = user?.quota?.[key] == null && user?.effective_quota?.[key]
  return inherited ? '默认 ' + inherited : '继承系统默认值'
}

async function saveUser() {
  if (busy.value || loadingDetail.value || !models.value.length || mode.value === 'detail') return
  const creating = mode.value === 'create'
  const username = form.username.trim()
  if (creating && !/^[A-Za-z0-9_.@-]{1,64}$/.test(username)) {
    return ElMessage.warning('账号仅支持英文字母、数字、下划线、点、@ 和短横线，最多 64 个字符')
  }
  if (!form.display_name.trim()) return ElMessage.warning('请填写姓名')
  if (!form.role) return ElMessage.warning('请选择角色')
  if (creating && temporary.value && !checkPassword(temporary.value)) return
  const quota: Quota = {}
  for (const { key, label, max } of limits) {
    const raw = quotaInputs[key]?.trim() || ''
    const value = raw ? Number(raw) : null
    if (value !== null && (!/^\d+$/.test(raw) || value < 1 || value > max)) {
      return ElMessage.warning(label + '应为 1 至 ' + max.toLocaleString('zh-CN') + ' 的整数')
    }
    const previous = current.value?.quota?.[key] ?? null
    if (previous !== value) quota[key] = value
  }
  const changes = {
    display_name: form.display_name.trim(),
    role: form.role,
    model_ids: [...form.model_ids],
    ...(Object.keys(quota).length ? { quota } : {}),
  }
  busy.value = true
  try {
    if (creating) {
      await api.post('/admin/users', {
        ...changes,
        account_type: 'person',
        username,
        temporary_password: temporary.value || undefined,
      })
    } else {
      const user = current.value
      if (!user) return
      await api.patch('/admin/users/' + user.id, changes, version(user))
    }
    drawer.value = false
    ElMessage.success(creating ? '用户已创建' : '用户信息已更新')
    if (creating) page.value = 1
    await loadUsers()
  } catch (error) {
    ElMessage.error(message(error))
  } finally {
    busy.value = false
  }
}

async function toggleStatus(user: User) {
  if (busy.value) return
  const enable = !!user.disabled_at
  const label = enable ? '启用' : '禁用'
  const keys = user.active_key_count == null ? '可用的' : ' ' + user.active_key_count + ' 把可用的'
  const effect = enable
    ? '启用后需重新登录，已冻结的 API Key 不会自动恢复。'
    : '禁用后将立即撤销全部会话' + (user.active_key_count === 0 ? '。' : '并冻结' + keys + ' API Key。')
  try {
    await ElMessageBox.confirm(
      '确定' + label + '账号“' + user.username + '”吗？' + effect,
      label + '用户',
      { type: 'warning', confirmButtonText: '确认' + label, cancelButtonText: '取消' },
    )
  } catch {
    return
  }
  busy.value = true
  try {
    const action = enable ? 'enable' : 'disable'
    await api.post('/admin/users/' + user.id + '/' + action, undefined, version(user))
    ElMessage.success('用户已' + label)
    await loadUsers()
  } catch (error) {
    ElMessage.error(message(error))
  } finally {
    busy.value = false
  }
}

const resetTarget = ref<User | null>(null)
const resetOpen = ref(false)
const resetPassword = ref('')

function openReset(user: User) {
  resetPassword.value = ''
  resetTarget.value = user
  resetOpen.value = true
}

async function confirmReset() {
  const user = resetTarget.value
  if (!user || busy.value || !checkPassword(resetPassword.value)) return
  busy.value = true
  try {
    await api.post(
      '/admin/users/' + user.id + '/reset-password',
      {
        temporary_password: resetPassword.value,
      },
      version(user),
    )
    resetOpen.value = false
    ElMessage.success('密码已重置，用户下次登录时需修改密码')
    await loadUsers()
  } catch (error) {
    ElMessage.error(message(error))
  } finally {
    busy.value = false
    resetPassword.value = ''
  }
}
</script>

<template>
  <div class="page-head">
    <div>
      <h1>用户管理</h1>
      <p>管理人员账号、角色和模型访问权限</p>
    </div>
    <div class="row wrap">
      <RegistrationReview @changed="search" /><Bulk @done="search" /><el-button
        type="primary"
        :icon="Plus"
        data-testid="users-create"
        :disabled="busy"
        @click="openUser('create')"
        >新建用户</el-button
      >
    </div>
  </div>

  <section class="panel" aria-label="用户列表">
    <form class="toolbar filters" @submit.prevent="search">
      <el-input
        v-model="keyword"
        placeholder="搜索账号或姓名"
        aria-label="搜索账号或姓名"
        data-testid="users-search"
        clearable
        maxlength="128"
        :prefix-icon="Search"
        @clear="search"
      />
      <el-select
        :model-value="role"
        placeholder="全部角色"
        aria-label="筛选角色"
        data-testid="users-role"
        clearable
        @change="filterRole"
      >
        <el-option v-for="(name, key) in roles" :key="key" :label="name" :value="key" />
      </el-select>
      <el-select
        v-model="status"
        placeholder="全部状态"
        aria-label="筛选状态"
        data-testid="users-status"
        clearable
        @change="search"
      >
        <el-option label="已启用" value="active" />
        <el-option label="已禁用" value="disabled" />
      </el-select>
      <el-button type="primary" native-type="submit" data-testid="users-submit">查询</el-button>
      <el-button @click="clearFilters">重置</el-button>
    </form>

    <el-table v-loading="loading" :data="users" row-key="id" data-testid="users-table">
      <el-table-column label="姓名 / 账号" min-width="185">
        <template #default="{ row }">
          <div class="identity">
            <span class="initial" aria-hidden="true">{{ row.display_name.slice(0, 1) }}</span>
            <div>
              <strong :title="row.display_name">{{ row.display_name }}</strong>
              <small :title="row.username">{{ row.username }}</small><small v-if="row.employee_no">工号 {{row.employee_no}}</small>
            </div>
          </div>
        </template>
      </el-table-column>
      <el-table-column label="角色" width="104">
        <template #default="{ row }"
          >{{ roleName(row) }}<br /><small>{{
            row.account_type === 'person' ? '人员' : '服务'
          }}</small></template
        >
      </el-table-column>
      <el-table-column label="状态" width="94">
        <template #default="{ row }">
          <span class="state" :class="{ disabled: row.disabled_at }">
            {{ row.disabled_at ? '已禁用' : '已启用' }}
          </span>
        </template>
      </el-table-column>
      <el-table-column label="模型权限" min-width="170">
        <template #default="{ row }">
          <div v-if="row.model_ids.length" class="grants">
            <el-tag v-for="id in row.model_ids" :key="id" type="info" size="small">
              {{ modelName(id) }}
            </el-tag>
          </div>
          <span v-else class="muted">未授权</span>
        </template>
      </el-table-column>
      <el-table-column label="并发上限" width="89"
        ><template #default="{ row }">{{ row.effective_quota.max_concurrency }}</template></el-table-column
      >
      <el-table-column label="今日 / 本月已知 Token" width="180"
        ><template #default="{ row }"
          >{{ row.today_tokens ?? '—' }} / {{ row.month_tokens ?? '—' }}</template
        ></el-table-column
      >
      <el-table-column label="最近登录 / 最近调用" width="180"
        ><template #default="{ row }"
          >{{ stamp(row.last_login) }}<br /><small>{{ stamp(row.last_call) }}</small></template
        ></el-table-column
      >
      <el-table-column label="操作" width="242" fixed="right">
        <template #default="{ row }">
          <el-button link type="primary" data-testid="user-detail" @click="openUser('detail', row)"
            >详情</el-button
          >
          <el-button
            link
            type="primary"
            data-testid="user-edit"
            :disabled="busy || !row.role"
            @click="openUser('edit', row)"
            >编辑</el-button
          >
          <el-button
            link
            type="primary"
            data-testid="user-reset"
            :disabled="busy || !row.role"
            @click="openReset(row)"
            >重置密码</el-button
          >
          <el-button
            link
            :type="row.disabled_at ? 'primary' : 'danger'"
            data-testid="user-toggle"
            :disabled="busy"
            @click="toggleStatus(row)"
            >{{ row.disabled_at ? '启用' : '禁用' }}</el-button
          >
        </template>
      </el-table-column>
      <template #empty>
        <div v-if="!loading" class="empty">
          <span>{{ listError || '暂无符合条件的用户' }}</span>
          <el-button v-if="listError" link type="primary" @click="loadUsers">重新加载</el-button>
        </div>
      </template>
    </el-table>
    <div class="pager">
      <el-pagination
        v-model:current-page="page"
        v-model:page-size="pageSize"
        :total="total"
        layout="total, sizes, prev, pager, next"
        :page-sizes="[10, 20, 50, 100]"
        @current-change="loadUsers"
        @size-change="search"
      />
    </div>
  </section>

  <el-drawer
    v-model="drawer"
    :title="title"
    size="min(520px, 100vw)"
    destroy-on-close
    :close-on-click-modal="false"
    :close-on-press-escape="!busy"
    :show-close="!busy"
    @close="closeUser"
  >
    <el-skeleton v-if="loadingDetail" :rows="7" animated />
    <template v-else-if="mode === 'detail' && current">
      <el-descriptions :column="1" border label-width="108">
        <el-descriptions-item label="账号">{{ current.username }}</el-descriptions-item>
        <el-descriptions-item label="姓名">{{ current.display_name }}</el-descriptions-item>
        <el-descriptions-item label="账号类型">{{
          current.account_type === 'service' ? '服务账号' : '人员账号'
        }}</el-descriptions-item>
        <el-descriptions-item label="角色">{{ roleName(current) }}</el-descriptions-item>
        <el-descriptions-item label="状态">{{
          current.disabled_at ? '已禁用' : '已启用'
        }}</el-descriptions-item>
        <el-descriptions-item v-if="current.role" label="登录改密">
          {{ current.must_change_password ? '下次登录需修改密码' : '无需改密' }}
        </el-descriptions-item>
        <el-descriptions-item v-if="current.active_key_count != null" label="可用 Key">
          {{ current.active_key_count }} 把
        </el-descriptions-item>
        <el-descriptions-item label="模型权限">
          <div v-if="current.model_ids.length" class="grants">
            <el-tag v-for="id in current.model_ids" :key="id">{{ modelName(id) }}</el-tag>
          </div>
          <span v-else>未授权</span>
        </el-descriptions-item>
        <el-descriptions-item label="创建时间">{{ stamp(current.created_at) }}</el-descriptions-item>
        <el-descriptions-item v-if="current.updated_at" label="更新时间">{{
          stamp(current.updated_at)
        }}</el-descriptions-item>
        <el-descriptions-item v-if="current.disabled_at" label="禁用时间">{{
          stamp(current.disabled_at)
        }}</el-descriptions-item>
      </el-descriptions>
      <UserUsage :key="current.id" :user="current" />
      <h3 class="limits-title">生效限额</h3>
      <dl class="effective-limits">
        <div v-for="limit in limits" :key="limit.key">
          <dt>{{ limit.label }}</dt>
          <dd>
            {{ current.effective_quota?.[limit.key]?.toLocaleString('zh-CN') ?? '—' }}
            <small v-if="current.quota?.[limit.key] == null" class="muted">继承默认</small>
          </dd>
        </div>
      </dl>
    </template>
    <el-form v-else :model="form" label-position="top" :disabled="busy" @submit.prevent="saveUser">
      <el-form-item label="账号" required>
        <el-input
          v-model="form.username"
          :disabled="mode === 'edit'"
          placeholder="请输入登录账号"
          data-testid="user-username"
          maxlength="64"
          autocomplete="off"
        />
      </el-form-item>
      <el-form-item label="姓名" required>
        <el-input
          v-model="form.display_name"
          placeholder="请输入姓名"
          maxlength="128"
          data-testid="user-display-name"
        />
      </el-form-item>
      <el-form-item label="角色" required>
        <el-select v-model="form.role" data-testid="user-role" aria-label="用户角色">
          <el-option v-for="(name, key) in roles" :key="key" :label="name" :value="key" />
        </el-select>
      </el-form-item>
      <el-form-item v-if="mode === 'create'" label="临时密码">
        <el-input
          v-model="temporary"
          type="password"
          show-password
          maxlength="128"
          autocomplete="new-password"
          placeholder="选填，12 至 128 个字符"
          data-testid="user-temporary-password"
        />
        <p class="hint">留空时，管理员设置密码后用户才能登录。首次登录需修改密码。</p>
      </el-form-item>
      <el-form-item label="模型权限">
        <el-button v-if="modelError" type="primary" link @click="loadModels">重新加载模型目录</el-button>
        <el-checkbox-group v-else v-model="form.model_ids" class="model-options" data-testid="user-models">
          <el-checkbox v-for="model in grantable" :key="model.model_id" :value="model.model_id">
            {{ model.display_name }}
          </el-checkbox>
        </el-checkbox-group>
        <p class="hint">未勾选表示不授予模型权限。当前环境未接入模型服务。</p>
      </el-form-item>
      <h3 class="limits-title">账号限额</h3>
      <p class="hint">可单独设置每一项。留空或清空后继承系统默认值。</p>
      <div class="limit-fields">
        <el-form-item v-for="limit in limits" :key="limit.key" :label="limit.label">
          <el-input
            v-model="quotaInputs[limit.key]"
            inputmode="numeric"
            clearable
            :data-testid="'user-quota-' + limit.key"
            :placeholder="quotaHint(limit.key)"
          />
        </el-form-item>
      </div>
    </el-form>
    <template #footer>
      <el-button :disabled="busy" @click="drawer = false">{{
        mode === 'detail' ? '关闭' : '取消'
      }}</el-button>
      <el-button v-if="mode === 'detail' && current?.role" type="primary" @click="mode = 'edit'">
        编辑用户
      </el-button>
      <el-button
        v-else-if="mode !== 'detail'"
        type="primary"
        :loading="busy"
        :disabled="loadingDetail || !models.length"
        data-testid="user-save"
        @click="saveUser"
      >
        {{ mode === 'create' ? '确认创建' : '保存修改' }}
      </el-button>
    </template>
  </el-drawer>

  <el-dialog
    v-model="resetOpen"
    title="重置密码"
    width="min(440px, 94vw)"
    destroy-on-close
    :close-on-click-modal="false"
    :close-on-press-escape="!busy"
    :show-close="!busy"
    @close="resetPassword = ''"
  >
    <p class="reset-note">
      确认重置账号
      <strong>{{ resetTarget?.username }}</strong> 的密码？该用户将退出所有会话，下次登录需修改密码，现有
      API Key 状态不变。
    </p>
    <el-input
      v-model="resetPassword"
      type="password"
      show-password
      autocomplete="new-password"
      aria-label="新临时密码"
      placeholder="请输入 12 至 128 个字符的临时密码"
      maxlength="128"
      data-testid="reset-password"
      :disabled="busy"
    />
    <template #footer>
      <el-button :disabled="busy" @click="resetOpen = false">取消</el-button>
      <el-button type="primary" :loading="busy" data-testid="reset-submit" @click="confirmReset"
        >确认重置</el-button
      >
    </template>
  </el-dialog>
</template>

<style scoped>
.filters {
  flex-wrap: wrap;
}
.filters .el-input {
  max-width: 290px;
}
.filters .el-select {
  width: 145px;
}
.filters .el-button + .el-button {
  margin-left: 0;
}
.identity {
  display: flex;
  align-items: center;
  gap: 10px;
}
.initial {
  flex: none;
  display: grid;
  place-items: center;
  width: 34px;
  height: 34px;
  border-radius: 50%;
  background: var(--canvas);
  color: var(--blue);
  font-weight: 600;
}
.identity div {
  min-width: 0;
}
.identity strong,
.identity small {
  display: block;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  line-height: 21px;
}
.identity strong {
  color: var(--body);
  font-weight: 600;
}
.identity small,
.muted,
.hint {
  color: var(--muted);
}
.state {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  color: var(--safe);
}
.state::before {
  content: '';
  width: 6px;
  height: 6px;
  border-radius: 50%;
  background: currentColor;
}
.state.disabled {
  color: var(--warn);
}
.grants {
  display: flex;
  flex-wrap: wrap;
  gap: 5px;
}
.pager {
  display: flex;
  justify-content: flex-end;
  padding: 18px 20px;
  overflow: auto;
}
.empty {
  display: flex;
  gap: 12px;
  align-items: center;
  justify-content: center;
  min-height: 150px;
}
.model-options {
  display: grid;
  width: 100%;
  gap: 6px;
}
.model-options .el-checkbox {
  height: auto;
  min-height: 40px;
  padding: 8px 12px;
  margin: 0;
  border: 1px solid var(--line);
  border-radius: 6px;
}
.model-options .is-checked {
  background: var(--canvas);
  border-color: #9cbff5;
}
.hint {
  font-size: 12px;
  line-height: 1.65;
  margin: 7px 0 0;
}
.limits-title {
  margin: 24px 0 6px;
  padding-top: 18px;
  border-top: 1px solid var(--line);
  font-size: 15px;
  color: var(--body);
}
.limit-fields,
.effective-limits {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 0 16px;
  margin: 16px 0 0;
}
.effective-limits {
  gap: 18px;
}
.effective-limits dt {
  color: var(--muted);
  font-size: 13px;
}
.effective-limits dd {
  display: flex;
  flex-wrap: wrap;
  align-items: baseline;
  gap: 8px;
  margin: 4px 0 0;
  color: var(--body);
}
.reset-note {
  line-height: 1.75;
  margin: 0 0 18px;
  overflow-wrap: anywhere;
}
@media (max-width: 700px) {
  .filters .el-input {
    max-width: none;
  }
  .filters .el-select {
    flex: 1;
    min-width: 115px;
  }
  .pager {
    justify-content: flex-start;
  }
}
</style>
