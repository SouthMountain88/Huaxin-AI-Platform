<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { ElMessageBox, ElMessage } from 'element-plus'
import { ChatLineRound, MoreFilled, Search, EditPen, Delete, Plus } from '@element-plus/icons-vue'
import { api, stamp } from './api'
interface Item {
  id: string
  title: string
  updated: string
}
const props = defineProps<{ active: string; busy: boolean; revision: number }>()
const emit = defineEmits<{ open: [id: string]; fresh: []; removed: [id: string] }>()
const items = ref<Item[]>([]),
  term = ref('')
const groups = computed(() => {
  const today = stamp(new Date().toISOString()).slice(0, 10)
  const result: Record<string, Item[]> = {}
  for (const row of items.value) {
    const days = Math.round((Date.parse(today) - Date.parse(stamp(row.updated).slice(0, 10))) / 86400000)
    const label = days <= 0 ? '今天' : days === 1 ? '昨天' : days < 7 ? '最近 7 天' : '更早'
    ;(result[label] ??= []).push(row)
  }
  return result
})
const endpoint = '/playground/conversations'
watch(
  [term, () => props.revision],
  (_, __, cleanup) => {
    const ctrl = new AbortController()
    const timer = setTimeout(
      async () => {
        try {
          const { data } = await api.post(
            endpoint,
            { action: 'list', search: term.value },
            { signal: ctrl.signal },
          )
          if (!ctrl.signal.aborted) items.value = data.items
        } catch {
          if (!ctrl.signal.aborted) ElMessage.error('暂时无法读取历史对话')
        }
      },
      term.value ? 180 : 0,
    )
    cleanup(() => {
      clearTimeout(timer)
      ctrl.abort()
    })
  },
  { immediate: true },
)
async function update(row: Item, action: string) {
  if (props.busy) return
  try {
    if (action === 'delete') {
      await ElMessageBox.confirm(
        '删除「' + row.title + '」及关联消息和附件？此操作无法撤销，已产生的用量仍会保留。',
        '删除对话',
        { confirmButtonText: '确认删除', cancelButtonText: '取消', type: 'warning' },
      )
      const { data } = await api.post(endpoint, { action, id: row.id })
      items.value = items.value.filter((x) => x.id !== row.id)
      emit('removed', row.id)
      if (data.cleanup_pending) ElMessage.warning('记录已删除，文件清理未完成，请联系管理员')
    } else {
      const { value } = await ElMessageBox.prompt('对话标题', '重命名', {
        inputValue: row.title,
        inputValidator: (v) => !!v?.trim() && v.length <= 96,
        inputErrorMessage: '请输入 1 至 96 个字符',
        confirmButtonText: '保存',
        cancelButtonText: '取消',
      })
      const { data } = await api.post(endpoint, { action, id: row.id, title: value.trim() })
      items.value = [data, ...items.value.filter((x) => x.id !== row.id)].filter((x) =>
        x.title.toLowerCase().includes(term.value.trim().toLowerCase()),
      )
    }
  } catch (e) {
    if (e !== 'cancel' && e !== 'close') ElMessage.error('未能更新对话，请刷新后再试')
  }
}
function start() {
  term.value = ''
  emit('fresh')
}
</script>
<template>
  <div role="complementary" class="history" aria-label="历史对话">
    <el-button class="new-chat" type="primary" :icon="Plus" :disabled="busy" @click="start"
      >新建对话</el-button
    >
    <el-input v-model="term" maxlength="96" placeholder="搜索对话标题" aria-label="搜索对话标题" :prefix-icon="Search" clearable />
    <div class="results" tabindex="0" aria-label="对话列表">
      <div v-for="(rows, date) in groups" :key="date">
        <h4>{{ date }}</h4>
        <div v-for="row in rows" :key="row.id" class="past" :aria-current="row.id===active" :class="{ active: row.id === active }">
          <button :title="row.title" class="open" :disabled="busy" @click="emit('open', row.id)">
            <el-icon><ChatLineRound /></el-icon><span>{{ row.title }}</span>
          </button>
          <el-dropdown trigger="click" @command="(action: string) => update(row, action)" :disabled="busy">
            <button aria-label="对话操作" :disabled="busy">
              <el-icon><MoreFilled /></el-icon>
            </button>
            <template #dropdown
              ><el-dropdown-menu
                ><el-dropdown-item command="rename" :icon="EditPen">重命名</el-dropdown-item
                ><el-dropdown-item command="delete" :icon="Delete"
                  >删除对话</el-dropdown-item
                ></el-dropdown-menu
              ></template
            >
          </el-dropdown>
        </div>
      </div>
      <p v-if="!items.length">{{ term ? '没有匹配的对话' : '首次发送后，对话将显示在这里' }}</p>
    </div>
  </div>
</template>
<style scoped>
.history {
  flex:1;
  display:flex;
  flex-direction:column;
  gap:12px;
  min-height:196px;
  padding-bottom:8px;
}
.past,
button {
  display: flex;
  align-items: center;
}

button:not(.el-button) {
  border: none;
  cursor: pointer;
  background: transparent;
  color: inherit;
  font: inherit;
  gap: 9px;
  padding: 7px;
  border-radius: 7px;
}
button:not(.el-button):hover {
  background: var(--surface);
}
.new-chat {
  border-radius: 8px;
  height: 39px;flex-shrink:0;
}
.results {
  overflow: auto;
  flex: 1;
}
h4,
p {
  font-size: 12px;
  color: var(--muted);
  margin: 12px 7px;
  font-weight: 500;
  line-height: 1.7;
}
.past {
  font-size: 13px;
  margin-bottom: 4px;
  gap: 2px;
  color: var(--body);
  border-radius: 8px;
  padding: 2px;
}
.past:hover {
  background: var(--surface);
}
.past.active {
  color: var(--blue);
  background: var(--tint);
  font-weight: 600;
}
.open {
  flex: 1;
  min-width: 0;
  text-align: left;
}
.open span {
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}
.el-icon {
  font-size: 16px;
  flex: none;
}
.results{overscroll-behavior:contain;scrollbar-gutter:stable}
.history .el-input{flex:none}
.past .el-dropdown{flex:none}
</style>
