<script setup lang="ts">
import { ref } from 'vue'
import { api } from './api'
import { ElMessage } from 'element-plus'
const emit = defineEmits(['done'])
const open = ref(false),
  busy = ref(false),
  file = ref<File>(),
  preview = ref<any>()
function select(e: Event) {
  file.value = (e.target as HTMLInputElement).files?.[0]
  preview.value = null
}
async function submit(commit = false) {
  if (busy.value || !file.value) return
  busy.value = true
  const data = new FormData()
  data.set('file', file.value)
  data.set('mode', commit ? 'commit' : 'preview')
  data.set('digest', preview.value?.digest || '')
  try {
    const r = await api.post('/admin/users/import', data)
    if (commit) {
      open.value = false
      ElMessage.success('已导入 ' + r.data.count + ' 位员工')
      emit('done')
    } else preview.value = r.data
  } catch (e) {
    preview.value = null
    ElMessage.error((e as Error).message)
  } finally {
    busy.value = false
  }
}
function resetView() {
  open.value = true
  file.value = undefined
  preview.value = null
}
</script>
<template>
  <el-button
    @click="resetView"
    >导入 CSV</el-button
  >
  <el-dialog
    v-model="open"
    append-to-body
    destroy-on-close
    title="批量导入员工"
    width="510px"
    :close-on-click-modal="false"
  >
    <p>使用 UTF-8 格式，限 500 行、256 KiB。新员工无口令和模型授权，导入后需分配权限并重置密码。</p>
    <p class="block">
      <a
        href="data:text/csv;charset=utf-8,%EF%BB%BFusername%2Cdisplay_name%0D%0A"
        download="员工导入模板.csv"
        >下载模板</a
      >
    </p>
    <input class="block" type="file" accept=".csv" :disabled="busy" @change="select" />
    <div v-if="preview" class="block">
      共 {{ preview.count }} 行 · {{ preview.invalid }} 个错误
      <el-table v-if="preview.invalid" :data="preview.errors" max-height="255"
        ><el-table-column prop="line" label="行号" /><el-table-column prop="reason" label="问题"
      /></el-table>
    </div>
    <template #footer
      ><el-button :disabled="!file" :loading="busy" @click="submit()">预检</el-button
      ><el-button type="primary" :disabled="!preview || !!preview.invalid || busy" @click="submit(true)"
        >确认导入</el-button
      ></template
    ></el-dialog
  >
</template>
