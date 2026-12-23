<script setup lang="ts">
import { onMounted, ref } from 'vue'
import { ElMessage } from 'element-plus'
import { Check, Minus, ArrowRight } from '@element-plus/icons-vue'
import { api, roles } from '../api'
const counts = ref<Record<string, number>>()
onMounted(async () => {
  try {
    counts.value = (await api.get('/admin/dashboard')).data.roles
  } catch (e) {
    ElMessage.error((e as Error).message)
  }
})
const permissions = [
  ['查看本人账号、授权与限额', true],
  ['修改本人密码', true],
  ['创建用户、禁用与重置密码', false],
  ['分配人员角色、模型权限与限额', false],
  ['查看全平台操作审计', false],
  ['修改系统设置', false],
] as const
</script>
<template>
  <div class="page-head">
    <div>
      <h1>角色与权限</h1>
      <p>选择角色查看成员，在用户编辑页调整角色与模型授权</p>
    </div>
  </div>
  <div class="cards">
    <router-link
      class="panel"
      v-for="(name, key) in roles"
      :key="key"
      :to="{ path: '/admin/users', query: { role: key } }"
    >
      <h2>{{ name }}</h2>
      <p class="hint">
        {{
          key === 'admin'
            ? '管理三模型，个人调用需授权'
            : key === 'developer'
              ? '可按授权用 Key 调用三模型'
              : '仅可获授对话模型权限'
        }}
      </p>
      <div>
        <b>{{ counts ? counts[key] || 0 : '—' }} 人</b>管理成员 <el-icon><ArrowRight /></el-icon>
      </div>
    </router-link>
  </div>
  <div class="panel perms">
    <div class="panel-head">
      <h2>角色权限矩阵</h2>
      <el-tag type="info">固定角色</el-tag>
    </div>
    <table>
      <thead>
        <tr>
          <th>操作权限</th>
          <th v-for="name in roles" :key="name">{{ name }}</th>
        </tr>
      </thead>
      <tbody>
        <tr v-for="[label, all] in permissions" :key="label">
          <td>{{ label }}</td>
          <td v-for="(_, key) in roles" :key="key">
            <el-icon v-if="all || key === 'admin'" color="#089d83" aria-label="允许"><Check /></el-icon>
            <el-icon v-else color="#a3afc2" aria-label="无权限"><Minus /></el-icon>
          </td>
        </tr>
      </tbody>
    </table>
  </div>
</template>
<style scoped>
.cards {
  display: grid;
  grid-template-columns: repeat(3, 1fr);
  gap: 18px;
  margin-bottom: 22px;
}
.cards a {
  padding: 23px;
}
.cards a:hover {
  border-color: #95b5fa;
}
.cards h2,
.cards b {
  color: var(--ink);
}
.cards div {
  display: flex;
  gap: 6px;
  align-items: center;
  margin-top: 23px;
}
.cards b {
  margin-right: auto;
}
.perms {
  overflow: auto;
}
table {
  width: 100%;
  border-collapse: collapse;
  min-width: 545px;
}
th,
td {
  padding: 16px 22px;
  text-align: center;
  border-top: 1px solid var(--line);
}
th {
  background: var(--canvas);
  color: var(--body);
  font-weight: 500;
}
th:first-child,
td:first-child {
  text-align: left;
}
td .el-icon {
  font-size: 18px;
}
@media (max-width: 720px) {
  .cards {
    grid-template-columns: 1fr;
    gap: 10px;
  }
  .cards a {
    padding: 15px;
  }
  .cards div {
    margin-top: 10px;
  }
}
</style>
