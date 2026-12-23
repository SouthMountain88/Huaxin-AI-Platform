<script setup lang="ts">
import { ref } from 'vue'
import { ElMessage } from 'element-plus'
import { useRouter } from 'vue-router'
import { useSession, notifySessionChange } from '../session'
import { api } from '../api'
const props = defineProps<{ embedded?: boolean }>()
const router = useRouter(),
  auth = useSession()
const old = ref(''),
  password = ref(''),
  repeat = ref(''),
  busy = ref(false)
async function submit() {
  if (!old.value || password.value.length < 12 || !password.value.trim())
    return ElMessage.warning('请填写原密码，并设置至少 12 位的新密码')
  if (password.value !== repeat.value) return ElMessage.warning('两次输入的新密码不一致')
  if (password.value === old.value) return ElMessage.warning('新密码不能与原密码相同')
  busy.value = true
  try {
    await api.post('/me/password', { old_password: old.value, new_password: password.value })
    auth.set()
    notifySessionChange()
    ElMessage.success('已修改密码，请重新登录')
    await router.replace('/login')
  } catch (e) {
    ElMessage.error((e as Error).message)
  } finally {
    busy.value = false
    old.value = password.value = repeat.value = ''
  }
}
async function exit() {
  try {
    await auth.logout()
    await router.replace('/login')
  } catch (e) {
    ElMessage.error((e as Error).message)
  }
}
</script>
<template>
  <div :class="{ center: !props.embedded }">
    <form class="panel" @submit.prevent="submit">
      <h2>{{ props.embedded ? '修改密码' : '修改初始密码' }}</h2>
      <p class="hint">
        {{
          props.embedded ? '修改后所有会话将退出，请重新登录。' : '首次登录或重置密码后，请先设置新密码。'
        }}
      </p>
      <label for="old">原密码</label
      ><el-input
        id="old"
        v-model="old"
        type="password"
        show-password
        autocomplete="current-password"
        placeholder="请输入当前密码或临时密码"
        maxlength="128"
      />
      <label for="new">新密码</label
      ><el-input
        id="new"
        v-model="password"
        type="password"
        autocomplete="new-password"
        show-password
        placeholder="12 至 128 位"
        maxlength="128"
      />
      <label for="repeat">确认新密码</label
      ><el-input
        id="repeat"
        v-model="repeat"
        type="password"
        autocomplete="new-password"
        show-password
        placeholder="再次输入新密码"
        maxlength="128"
      />
      <div class="buttons">
        <el-button type="primary" native-type="submit" :loading="busy">确认修改</el-button>
        <el-button @click="exit">退出登录</el-button>
      </div>
    </form>
  </div>
</template>
<style scoped>
.center {
  display: grid;
  place-items: center;
  min-height: 100dvh;
  padding: 16px;
}
.center form {
  width: min(440px, 100%);
}
form {
  padding: 28px;
}
label {
  display: block;
  margin: 21px 0 8px;
}
.buttons {
  margin-top: 26px;
}
:deep(.el-input__wrapper) {
  height: 40px;
}
</style>
