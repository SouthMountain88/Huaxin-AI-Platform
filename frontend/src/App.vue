<script setup lang="ts">
import { ref, shallowRef, computed, watch, nextTick } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElMessage } from 'element-plus'
import {
  Sunny, Moon, Monitor,
  Cpu,
  DataAnalysis,
  Notebook,
  Grid,
  User,
  Key,
  Lock,
  Document,
  Setting,
  UserFilled,
  ArrowDown,
  SwitchButton,
  Expand,
  Fold,
} from '@element-plus/icons-vue'
import { environment, official } from './environment'
import PendingBadge from './PendingBadge.vue'
import { usePending } from './pending'
import Mark from './Mark.vue'
import HistorySide from './HistorySide.vue'
import type Chat from './pages/Chat.vue'
import { useSession } from './session'
import { roles } from './api'
const route = useRoute(),
  router = useRouter(),
  auth = useSession()
import { modes, mode } from './theme'
usePending()
const menu = ref(false)
const mobile = matchMedia('(max-width: 1040px)')
const narrow = ref(mobile.matches)
mobile.addEventListener('change',e=>{narrow.value=e.matches;menu.value=false})
const links = [
  ['/admin/dashboard', '算力总览', Grid],
  ['/admin/models', '模型管理', Cpu],
  ['/admin/users', '用户管理', User],
  ['/admin/api-keys', 'API Key 管理', Key],
  ['/admin/usage', '用量统计', DataAnalysis],
  ['/admin/requests', '调用日志', Notebook],
  ['/admin/roles', '角色与权限', Lock],
  ['/admin/audit-logs', '操作审计', Document],
  ['/admin/settings', '系统设置', Setting],
] as const
const workspace = computed(() => route.path.startsWith('/workspace/'))
const employeeLinks = [
  ['/workspace/api-keys', '我的 API Key', Key],
  ['/workspace/usage', '个人用量', DataAnalysis],
  ['/workspace/docs', 'API 开发文档', Document],
  ['/workspace/profile', '个人设置', UserFilled],
] as const
const isChat = computed(() => route.path === '/workspace/chat')
const view = shallowRef<InstanceType<typeof Chat>>()
const chat = computed(() => isChat.value ? view.value : undefined)
const collapsed = ref(false)
const hidden = computed(() => narrow.value ? !menu.value : workspace.value && collapsed.value)
const sidebarButton = ref<HTMLButtonElement>()
const closeButton = ref<HTMLButtonElement>()
function toggleSidebar() {
  if (narrow.value) menu.value = !menu.value
  else collapsed.value = !collapsed.value
  nextTick(() => (hidden.value ? sidebarButton : closeButton).value?.focus())
}
function selectChat(id = '') {
  menu.value = false
  if (!isChat.value) {
    void router.push({ path:'/workspace/chat', state:{chat:id} })
  } else if (id) void chat.value?.openChat(id)
  else chat.value?.fresh()
}
const isAdmin = computed(() => auth.user?.role === 'admin')
watch(
  () => route.path,
  () => {
    menu.value = false
  },
)
async function logout() {
  try {
    await auth.logout()
    await router.replace('/login')
  } catch (e) {
    ElMessage.error((e as Error).message)
  }
}
</script>

<template>
  <router-view v-if="route.path === '/register' || route.path === '/login' || route.path === '/change-password'" />
  <div class="shell" @keydown.esc="menu=false" :class="{ workspace, collapsed: workspace && !narrow && collapsed }" v-else-if="auth.user">
    <div class="shade" v-if="menu" @click="menu = false" />
    <aside id="sidebar" :inert="hidden" :class="{ open: menu }">
      <div class="brand">
        <Mark />
        <div><b>华芯 AI</b><small>PLATFORM</small></div>
        <button v-if="workspace" class="rail-toggle" ref="closeButton" aria-label="收起侧栏" @click="toggleSidebar"><el-icon><Fold/></el-icon></button>
      </div>
      <HistorySide v-if="workspace" :key="auth.user.id + auth.user.role"
        :active="chat?.active ?? ''" :busy="isChat && (!chat || chat.locked)"
        :revision="chat?.revision ?? 0"
        @fresh="selectChat()" @open="selectChat" @removed="chat?.removed($event)" />
      <nav :aria-label="workspace ? '员工工作台' : '平台管理'">
        <template v-if="!workspace && isAdmin">
          <small>平台管理</small>
          <router-link v-for="[path, name, icon] of links" :key="path" :to="path">
            <el-icon><component :is="icon" /></el-icon>{{ name }}
            <PendingBadge v-if="path === '/admin/users'" />
          </router-link>
        </template>
        <template v-else>
          <router-link v-for="[path, name, icon] of employeeLinks" :key="path" :to="path"
            ><el-icon><component :is="icon" /></el-icon>{{ name }}</router-link
          >
        </template>
      </nav>
      <div v-if="!workspace && !official" class="sidefoot"><i />{{ environment === 'phase5_real' ? '真实模型体验' : '本地验收环境' }}</div>
    </aside>
    <section class="main" :inert="workspace && menu && narrow">
      <header class="top">
        <button v-if="!workspace || hidden" class="toggle" ref="sidebarButton"
          :aria-label="workspace && !narrow ? '展开侧栏' : '菜单'" aria-controls="sidebar"
          :aria-expanded="!hidden" @click="toggleSidebar">
          <el-icon><component :is="menu ? Fold : Expand" /></el-icon>
        </button>
        <div v-if="workspace" class="workspace-title">{{ isChat ? chat?.modelTitle : '' }}</div>
        <div v-else class="crumb">
          <span>管理控制台</span
          ><em>/</em>{{ route.meta.title }}
        </div>
        <router-link
          v-if="isAdmin"
          class="switch"
          :to="workspace ? '/admin/dashboard' : '/workspace/chat'"
          >{{ workspace ? '管理控制台' : '员工工作台' }}</router-link
        >
        <span v-if="workspace && !official" class="mock-label"
          >{{ environment === 'local_mock' ? 'Mock' : '实机'
          }}<span> · {{ environment === 'local_mock' ? '本地' : '隔离' }}</span></span
        >
        <span v-else-if="!official" class="session-state">{{environment==='local_mock'?'Mock':'已登录'}}</span
        >
        <el-dropdown trigger="click">
          <button type="button" class="appearance" aria-label="切换主题" :title="modes[mode]">
            <el-icon><component :is="mode==='system'?Monitor:mode==='dark'?Moon:Sunny"/></el-icon>
          </button>
          <template #dropdown><el-dropdown-menu>
            <el-dropdown-item v-for="(label,key) in modes" :key="key" @click="mode=key">{{label}} {{key===mode?'✓':''}}</el-dropdown-item>
          </el-dropdown-menu></template>
        </el-dropdown>
        <el-dropdown trigger="click">
          <button class="account" aria-label="账号菜单">
            <span class="avatar">{{ auth.user.display_name.slice(0, 1) }}</span>
            <b>{{ auth.user.display_name }}</b
            ><small>{{ roles[auth.user.role] }}</small
            ><el-icon><ArrowDown /></el-icon>
          </button>
          <template #dropdown
            ><el-dropdown-menu>
              <el-dropdown-item :icon="User" @click="router.push('/workspace/profile')"
                >个人设置</el-dropdown-item
              >
              <el-dropdown-item divided :icon="SwitchButton" @click="logout">退出登录</el-dropdown-item>
            </el-dropdown-menu></template
          >
        </el-dropdown>
      </header>
      <main class="content"><router-view v-slot="{ Component }">
        <component :is="Component" ref="view" :key="auth.user.id + auth.user.role + route.fullPath" />
      </router-view></main>
    </section>
  </div>
</template>
<style>
.switch,
.mock-label {
  font-size: 13px;
  white-space: nowrap;
}
.mock-label {
  padding: 4px 9px;
  border-radius: 6px;
  color: var(--warn);
  background: color-mix(in srgb,var(--warn) 10%,var(--surface));
}
.workspace .main {
  background: var(--canvas);
}
/* Shared employee navigation. Console offsets stay unchanged. */
.shell.workspace {--rail:268px}
.shell.workspace aside {background:var(--canvas);padding:0 14px;width:min(var(--rail),88vw);overflow:auto}
.workspace .brand {padding:16px 6px;gap:12px}
.workspace .brand .himc{width:30px;height:41px}
.workspace .brand b{font-size:19px}
.workspace .brand small{font-size:9px}
.workspace .rail-toggle,.workspace .toggle{
  display:grid;place-items:center;width:32px;height:32px;border:0;background:transparent;
  border-radius:8px;color:var(--muted);font-size:18px;flex:none
}
.rail-toggle{margin-left:auto}
.workspace .rail-toggle:hover,.workspace .toggle:hover{background:var(--tint);color:var(--blue)}
.workspace.collapsed aside{display:none}
.workspace.collapsed .main{margin-left:0}
.workspace-title{flex:1;min-width:0;font-size:16px;font-weight:600;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.workspace nav{flex:none;border-top:1px solid var(--line);padding:9px 0 13px}
.shell.workspace nav a{height:36px;margin:2px 0;padding:0 12px;font-size:13px;gap:11px}
.shell.workspace nav a:hover{background:var(--surface)}
.workspace nav .el-icon{font-size:16px}
@media(max-width:550px){.workspace-title{font-size:14px}}

.workspace .content:has(.chat-room) {
  padding: 0;
  max-width: none;
}
.workspace .el-dialog {
  max-width: 94vw;
}
@media (max-width: 550px) {
  .top {
    padding: 0 12px;
    gap: 8px;
  }
  .top .account b,
  .mock-label span {
    display: none;
  }
  .top .crumb {
    font-size: 13px;
  }
  .mock-label {
    padding: 3px 5px;
  }
  .switch {
    font-size: 12px;
  }
}
</style>
