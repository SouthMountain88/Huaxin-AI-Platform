import { createApp, h } from 'vue'
import { createPinia } from 'pinia'
import { createRouter, createWebHistory } from 'vue-router'
import {
  ElMessage,
  ElLoading,
  ElConfigProvider,
  ElAlert,
  ElButton,
  ElCheckbox,
  ElCheckboxGroup,
  ElDescriptions,
  ElDescriptionsItem,
  ElDialog,
  ElDrawer,
  ElDropdown,
  ElDropdownItem,
  ElDropdownMenu,
  ElForm,
  ElFormItem,
  ElIcon,
  ElInput,
  ElOption,
  ElPagination,
  ElRadioButton,
  ElRadioGroup,
  ElSelect,
  ElSkeleton,
  ElTable,
  ElTableColumn,
  ElTag,
} from 'element-plus'
import zhCn from 'element-plus/es/locale/lang/zh-cn'
import 'element-plus/dist/index.css'
import 'element-plus/theme-chalk/dark/css-vars.css'
import './style.css'
import './design.css'
import App from './App.vue'
import { useSession, destination, sessionChannel } from './session'

const app = createApp({ render: () => h(ElConfigProvider, { locale: zhCn }, () => h(App)) })
app.use(createPinia())
for (const component of [
  ElAlert,
  ElButton,
  ElCheckbox,
  ElCheckboxGroup,
  ElDescriptions,
  ElDescriptionsItem,
  ElDialog,
  ElDrawer,
  ElDropdown,
  ElDropdownItem,
  ElDropdownMenu,
  ElForm,
  ElFormItem,
  ElIcon,
  ElInput,
  ElOption,
  ElPagination,
  ElRadioButton,
  ElRadioGroup,
  ElSelect,
  ElSkeleton,
  ElTable,
  ElTableColumn,
  ElTag,
])
  app.component(component.name!, component)
app.use(ElLoading)
const auth = useSession()
const router = createRouter({
  history: createWebHistory(),
  routes: [
    { path: '/workspace/chat', component: () => import('./pages/Chat.vue'), meta: { title: 'AI 对话' } },
    {
      path: '/workspace/usage',
      component: () => import('./pages/PersonalUsage.vue'),
      meta: { title: '个人用量中心' },
    },
    {
      path: '/workspace/docs',
      component: () => import('./pages/Docs.vue'),
      meta: { title: 'API 开发文档' },
    },
    { path: '/admin/models', component: () => import('./pages/Models.vue'), meta: { title: '模型管理' } },
    { path: '/admin/usage', component: () => import('./pages/Reports.vue'), meta: { title: '用量统计' } },
    {
      path: '/admin/requests',
      component: () => import('./pages/Reports.vue'),
      meta: { title: '调用日志' },
    },
    {
      path: '/admin/api-keys',
      component: () => import('./pages/Keys.vue'),
      meta: { title: 'API Key 管理' },
    },
    {
      path: '/workspace/api-keys',
      component: () => import('./pages/Keys.vue'),
      meta: { title: '我的 API Key' },
    },
    { path: '/register', component: () => import('./pages/Login.vue'), meta: { title: '员工注册申请' } },
    { path: '/login', component: () => import('./pages/Login.vue'), meta: { title: '账号登录' } },
    {
      path: '/change-password',
      component: () => import('./pages/Password.vue'),
      meta: { title: '修改初始密码' },
    },
    {
      path: '/admin/dashboard',
      component: () => import('./pages/Dashboard.vue'),
      meta: { title: '算力总览' },
    },
    { path: '/admin/users', component: () => import('./pages/Users.vue'), meta: { title: '用户管理' } },
    { path: '/admin/roles', component: () => import('./pages/Roles.vue'), meta: { title: '角色与权限' } },
    {
      path: '/admin/audit-logs',
      component: () => import('./pages/Audit.vue'),
      meta: { title: '操作审计' },
    },
    {
      path: '/admin/settings',
      component: () => import('./pages/Settings.vue'),
      meta: { title: '系统设置' },
    },
    {
      path: '/workspace/profile',
      component: () => import('./pages/Profile.vue'),
      meta: { title: '个人设置' },
    },
    { path: '/:pathMatch(.*)*', redirect: '/login' },
  ],
})
router.beforeEach(async (to) => {
  try {
    await auth.refresh()
  } catch (e) {
    ElMessage.error((e as Error).message)
  }
  return destination(auth.user, to.path)
})
router.afterEach((to) => {
  document.title = String(to.meta.title) + ' · 华芯 AI Platform'
})
window.addEventListener('session-expired', () => {
  if (auth.user) {
    auth.set()
    ElMessage.warning('会话已失效，请重新登录')
    void router.replace('/login')
  }
})
window.addEventListener('role-changed', () => void router.replace('/workspace/profile'))
if (sessionChannel) {
  sessionChannel.onmessage = () => {
    window.location.reload()
  }
}
window.addEventListener('pageshow', (event) => {
  if (event.persisted) {
    auth.set()
    window.location.reload()
  }
})
app.use(router)
app.mount('#app')
