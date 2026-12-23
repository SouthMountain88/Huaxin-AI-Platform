<script setup lang="ts">
import { modelName } from '../modelName'
import { ref, onMounted, onBeforeUnmount } from 'vue'
import { ElMessage } from 'element-plus'
import { useSession } from '../session'
import { api, roles } from '../api'
import Password from './Password.vue'
const auth = useSession()
const profile = ref<{ model_ids: string[]; effective_quota: Record<string, number> }>()
const limits = {
  daily_tokens: '每日 Token',
  monthly_tokens: '每月 Token',
  rpm: '请求 / 分钟',
  max_concurrency: '最大并发',
  max_input_bytes: '输入字节上限',
  max_output_tokens: '输出 Token 上限',
}
const life = new AbortController()
onBeforeUnmount(() => life.abort())
onMounted(async () => {
  try {
    profile.value = (await api.get('/me', { signal: life.signal })).data
  } catch (e) {
    if (!life.signal.aborted) ElMessage.error((e as Error).message)
  }
})
</script>
<template>
  <div class="page-head">
    <div>
      <h1>个人设置</h1>
      <p>查看账号信息、模型权限与使用限额</p>
    </div>
  </div>
  <div class="columns">
    <article class="panel" v-if="auth.user">
      <div class="intro">
        <span class="avatar">{{ auth.user.display_name[0] }}</span>
        <div>
          <h2>{{ auth.user.display_name }}</h2>
          <p class="hint">{{ auth.user.username }} · {{ roles[auth.user.role] }} · 账号已启用</p>
        </div>
      </div>
      <template v-if="profile">
        <h3>已授权模型</h3>
        <el-tag v-for="id in profile.model_ids" :key="id">{{ modelName(id) }}</el-tag>
        <p v-if="!profile.model_ids.length" class="hint">尚未获得模型授权</p>
        <h3>账号限额</h3>
        <dl>
          <div v-for="(label, k) in limits" :key="k">
            <dt>{{ label }}</dt>
            <dd>{{ profile.effective_quota[k]?.toLocaleString() }}</dd>
          </div>
        </dl>
        <p class="hint">以上为账号策略，日、月额度为软配额。单次请求还需满足模型上限。</p>
      </template>
    </article>
    <Password embedded />
  </div>
</template>
<style scoped>
.columns {
  display: grid;
  grid-template-columns: 1.3fr 1fr;
  gap: 20px;
}
article {
  padding: 26px;
}
.intro {
  display: flex;
  gap: 16px;
  align-items: center;
  overflow-wrap: anywhere;
  border-bottom: 1px solid var(--line);
  padding-bottom: 24px;
}
.avatar {
  width: 55px;
  height: 55px;
  font-size: 22px;
  flex-shrink: 0;
}
h3 {
  font-size: 15px;
  margin: 24px 0 14px;
}
.el-tag {
  margin: 0 6px 5px 0;
}
dl {
  display: grid;
  grid-template-columns: repeat(2, 1fr);
  gap: 18px;
}
dt {
  color: var(--muted);
  font-size: 13px;
}
dd {
  margin: 5px 0;
  font-size: 18px;
  font-weight: 600;
}
@media (max-width: 840px) {
  .columns {
    grid-template-columns: 1fr;
  }
}
</style>
