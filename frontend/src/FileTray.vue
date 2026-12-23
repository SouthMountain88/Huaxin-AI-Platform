<script setup lang="ts">
import { submissionId } from './copy' 
import { ElImage } from 'element-plus'
import { ref, computed, onBeforeUnmount, onMounted, reactive } from 'vue'
import { Document, Close } from '@element-plus/icons-vue'
import { api } from './api'
import { explain } from './stream'

const props = defineProps<{ busy: boolean }>()
interface Limits {
  count: number
  file_bytes: number
  total_bytes: number
  timeout_seconds: number
  extensions: string[]
  vision: boolean
  image_count: number
  ttl_seconds: number
}
interface Item {
  file:File
  sid:string
  name: string
  size: number
  ext: string
  url?: string
  id?: string
  parts: string[]
  selected: number[]
  notes: string[]
  controller: AbortController
  percent: number
  error: string
  query: string
  tip: string
  expiry?: number
}
const input = ref<HTMLInputElement>(),
  files = ref<Item[]>([]),
  limits = ref<Limits>(),
  warning = ref('')
const alive = new AbortController()
const accept = computed(() => limits.value?.extensions.map((x) => '.' + x).join(','))
const size = (n: number) =>
  n < 1024 ? n + ' B' : n < 1048576 ? Math.ceil(n / 1024) + ' KB' : +(n / 1048576).toFixed(1) + ' MB'
const ready = computed(() => files.value.every((f) => f.id && !f.error && f.selected.length > 0))
// Shared notices are shown once. Per-file warnings stay beside their file.
const commonNotes = computed(() => {
  const [first,...others] = files.value
  if (!first || !others.length || !ready.value) return []
  return first.notes.filter(note=>others.every(file=>file.notes.includes(note)))
})
const coverage = computed(() =>
  files.value
    .map(
      (f) =>
        f.name +
        ' · ' +
        (f.selected.length === f.parts.length
          ? f.parts.length + ' 段'
          : f.selected.length + '/' + f.parts.length + ' 段（部分）') +
        (f.notes.length ? ' · ' + f.notes.join(' / ') : ''),
    )
    .join('；'),
)
const references = computed(() =>
  files.value.map((f) => ({
    id: f.id,
    ...(f.parts.length === f.selected.length ? {} : { parts: f.selected }),
  })),
)
onMounted(async () => {
  try {
    limits.value = (await api.post('/playground/file-limits', {}, { signal: alive.signal })).data
  } catch {
    warning.value = '附件功能暂不可用'
  }
})
function discard(id: string) {
  void api.delete('/playground/files/' + id).catch(() => {
    if (!alive.signal.aborted) warning.value = '附件清理未确认，退出或到期后自动清理'
  })
}
function remove(f: Item) {
  f.controller.abort()
  clearTimeout(f.expiry)
  if (f.id) discard(f.id)
  if (f.url) URL.revokeObjectURL(f.url)
  files.value = files.value.filter((item) => item !== f)
  warning.value = ''
}
function clear() {
  for (const f of [...files.value]) remove(f)
  warning.value = ''
}
onBeforeUnmount(() => {
  alive.abort()
  clear()
})
async function upload(file: File, f: Item, limit: Limits) {
  try {
    const { data } = await api.post('/playground/files', file, {
      signal: f.controller.signal,
      timeout: (limit.timeout_seconds + 55) * 1000,
      headers: {
        'Content-Type': file.type || 'application/octet-stream',
        'X-File-Name': encodeURIComponent(file.name),
      },
      onUploadProgress: (e) => {
        f.percent = Math.min(100, Math.floor((e.loaded / file.size) * 100))
      },
    })
    if (f.controller.signal.aborted) {
      discard(data.id)
      return
    }
    f.id = data.id
    f.parts = data.parts
    f.notes = data.notes
    f.selected = f.parts.map((_, i) => i)
    if (['jpg', 'jpeg', 'png', 'webp'].includes(f.ext)) f.url = URL.createObjectURL(file)
    f.expiry = window.setTimeout(() => {
      if (f.url) URL.revokeObjectURL(f.url)
      f.url = undefined
      f.error = '已过期，请移除并重新上传'
    }, data.ttl_seconds * 1000)
  } catch (err) {
    const e = err as Error & { status?: number }
    f.error =
      e.status === 413
        ? '会话附件已超限，请移除或拆分文件'
        : e.status === 415
          ? '文件类型不匹配'
          : e.status === 422
            ? e.message
            : explain(e.status || 0, e.message)
  }
}
function add(list: FileList | null) {
  const l = limits.value
  if (!l || props.busy || !list) return
  warning.value = ''
  let total = files.value.reduce((sum, x) => sum + x.size, 0)
  for (const file of Array.from(list)) {
    if (
      files.value.length >= l.count ||
      file.size > l.file_bytes ||
      !file.size ||
      total + file.size > l.total_bytes
    ) {
      warning.value = '未添加部分文件，请检查空文件或大小及数量限制'
      continue
    }
    const ext = file.name.split('.').pop()?.toLowerCase() || ''
    if (!l.extensions.includes(ext)) {
      warning.value = '格式不支持，请转换为文档、文本或静态图片'
      continue
    }
    if (
      l.vision &&
      ['png', 'jpeg', 'jpg', 'webp'].includes(ext) &&
      files.value.filter((f) => ['png', 'jpg', 'jpeg', 'webp'].includes(f.ext)).length >= l.image_count
    ) {
      warning.value = '原生视觉当前最多同时使用 ' + l.image_count + ' 张图片，请移除其他图片'
      continue
    }
    total += file.size
    const f = reactive<Item>({
      file,sid:submissionId(),name: file.name,
      size: file.size,
      ext,
      controller: new AbortController(),
      percent: 0,
      error: '',
      parts: [],
      selected: [],
      notes: [],
      query: '',
      tip: '',
    })
    files.value.push(f)
    void upload(file, f, l)
  }
}
function paste(e: ClipboardEvent) {
  if (e.clipboardData?.files.length) {
    e.preventDefault()
    add(e.clipboardData.files)
  }
}
function pick() {
  if (!limits.value) warning.value = '附件服务未就绪，请刷新页面'
  else input.value?.click()
}
async function match(f: Item) {
  const query = f.query.trim()
  if (!query || props.busy) return
  try {
    const { data } = await api.post(
      '/playground/files/' + f.id + '/match',
      { keywords: query },
      { signal: f.controller.signal },
    )
    if (props.busy) return
    if (data.parts.length) f.selected = data.parts
    f.tip = data.parts.length ? '已选中含任一关键词的片段' : '未找到匹配，保持原范围'
  } catch {
    f.tip = '未能筛选，请检查附件是否过期'
  }
}
function selectFiles() {
  if (!input.value) return
  add(input.value.files)
  input.value.value = ''
}
function selectAll(f: Item, chosen: boolean) {
  f.selected = chosen ? f.parts.map((_, n) => n) : []
  f.tip = ''
}
function bind(ids: string[]) {
  const out = files.value.map((f, i) => ({
    id: ids[i],
    name: f.name,
    size: f.size,
    available: true,
    parts: f.parts,
    selected: [...f.selected],
  }))
  for (const f of files.value) {
    clearTimeout(f.expiry)
    if (f.url) URL.revokeObjectURL(f.url)
  }
  files.value = []
  warning.value = ''
  return out
}
const pictureCount=computed(()=>files.value.filter(f=>['png','jpg','jpeg','webp'].includes(f.ext)).length)
const imageLimit=computed(()=>limits.value?.vision ? limits.value.image_count : 5)
const originals=computed(()=>files.value.map(({id,file,sid})=>({id,file,sid})))
defineExpose({ originals,pictureCount, imageLimit, bind, pick, add, paste, clear, ready, references, coverage })
</script>
<template>
  <input type="file" hidden multiple ref="input" :accept="accept" @change="selectFiles" />
  <p v-if="warning" role="alert" class="warn">{{ warning }}</p>
  <div v-if="files.length && limits" class="tray" aria-label="当前附件">
    <div class="info">
      {{ limits.vision ? `原生视觉 · 待发送图片 ${pictureCount} / ${limits.image_count}` : '仅 OCR 文字识别，不分析图形' }} · 待发送 · {{ Math.ceil(limits.ttl_seconds / 60) }} 分钟内发送 · 最多 {{ limits.count }} 件，单件
      {{ size(limits.file_bytes) }}，合计 {{ size(limits.total_bytes) }}
    </div>
    <div class="info" v-for="note in commonNotes" :key="note">{{note}}</div>
    <section v-for="(f, i) in files" :key="i" class="file" :class="{picture: f.url && f.id && !f.error}">
      <div class="row">
        <el-image v-if="f.url" style="width:44px;height:44px;flex:none" fit="cover" :src="f.url" :preview-src-list="[f.url]" preview-teleported alt="点击预览图片" />
        <el-icon v-else><Document /></el-icon>
        <div class="meta">
          <strong :title="f.name">{{ f.name }}</strong
          ><small>{{ f.ext.toUpperCase() }} · {{ size(f.size) }}</small>
        </div>
        <span v-if="f.error" class="warn">{{ f.error }}</span>
        <span v-else-if="!f.id" role="status"
          ><progress :value="f.percent === 100 ? undefined : f.percent" max="100"></progress
          >{{ f.percent === 100 ? '文档解析中…' : '上传 ' + f.percent + '%' }}</span
        >
        <span v-else :class="{ warn: f.selected.length !== f.parts.length }"
          >{{ f.selected.length === f.parts.length ? '已就绪' : '仅分析所选' }} · {{ f.selected.length }}/{{
            f.parts.length
          }}
          段</span
        >
        <button
          type="button"
          :aria-label="(f.id || f.error ? '移除 ' : '取消 ') + f.name"
          :disabled="busy"
          @click="remove(f)"
        >
          <el-icon><Close /></el-icon>
        </button>
      </div>
      <div v-for="s in f.notes.filter(note=>!commonNotes.includes(note))" :key="s" class="notes">{{ s }}</div>
      <details v-if="f.parts.length > 1 && !f.error">
        <summary>选择范围 · 仅在所选内容中定位</summary>
        <fieldset :disabled="busy">
          <input
            type="search"
            v-model="f.query"
            placeholder="输入问题关键词，空格分隔"
            aria-label="关键词"
            maxlength="150"
            @keydown.enter.stop.prevent="match(f)"
          />
          <button type="button" @click="match(f)">筛选并勾选</button>
          <button type="button" @click="selectAll(f, true)">全选</button>
          <button type="button" @click="selectAll(f, false)">全不选</button>
          {{ f.tip }}
          <label v-for="(label, n) in f.parts" :key="n"
            ><input type="checkbox" v-model="f.selected" :value="n" /> {{ label }}</label
          >
        </fieldset>
      </details>
    </section>
  </div>
</template>
<style scoped>
.tray {
  display:grid;
  grid-template-columns:repeat(auto-fit,minmax(min(100%,250px),1fr));
  gap:6px;
  text-align: left;
  max-height: 38dvh;
  overflow: auto;
  overscroll-behavior: contain;
  margin-bottom: 8px;
  color: var(--body);
  font-size: 13px;
}
.info {grid-column:1/-1}
.info,
.notes,
small {
  color: var(--muted);
  font-size: 12px;
  line-height: 1.6;
}
.file {
  border: 1px solid var(--line);
  background: var(--canvas);
  padding: 8px 12px;
  border-radius: 12px;
  margin: 6px 0;
}
.row {
  display: flex;
  gap: 10px;
  align-items: center;
}
.row > .el-icon {
  font-size: 22px;
}
.meta {
  flex: 1;
  min-width: 58px;
}
strong,
small,
label {
  display: block;
}
strong {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  color: var(--ink);
}
img {
  width: 58px;
  height: 40px;
  border-radius: 5px;
  object-fit: contain;
  background: var(--surface);
}
button,
summary {
  color: var(--blue);
  cursor: pointer;
  background: none;
  border: none;
  padding: 5px;
  font-size: 13px;
}
.row button {
  font-size: 17px;
  display: flex;
}
fieldset {
  padding: 5px;
  border: 0;
  min-width: 0;
  color: var(--ink);
}
label {
  margin-top: 6px;
  overflow-wrap: anywhere;
}
input[type='search'] {
  border: 1px solid #ccdaf1;
  padding: 6px;
  border-radius: 7px;
  max-width: 100%;
}
.warn {
  color: var(--warn);
  font-size: 13px;
}
.row span {
  max-width: 43%;
}
@media (max-width: 600px) {
  .file {
    padding: 5px 8px;
  }
  .row {
    gap: 6px;
  }
  .row,
  button,
  summary,
  .notes,
  .info {
    font-size: 12px;
  }
}
@media (max-height: 600px) {
  .tray {
    max-height: 24dvh;
  }
}
progress {
  width: 50px;
  margin-right: 6px;
}

.tray:has(.picture):not(:has(.file:not(.picture))){grid-template-columns:repeat(auto-fit,minmax(min(100%,126px),1fr));max-height:25dvh}
.file.picture{min-width:0;padding:6px;margin:0;background:var(--canvas)}
.picture .row{gap:5px;position:relative;display:grid;grid-template-columns:44px minmax(0,1fr)}
.picture .row .meta{min-width:0;padding-right:12px}
.picture .row span{grid-column:1/-1;font-size:11px;max-width:100%}
.picture .row button{position:absolute;top:-4px;right:-5px;padding:3px}
.picture .el-image{border-radius:7px}
.picture .notes{overflow-wrap:anywhere}
@media(max-width:520px){
  .tray:has(.picture):not(:has(.file:not(.picture))){
    grid-template-columns:repeat(auto-fit,minmax(58px,1fr));
    max-height:27dvh;
  }
  .picture .row{display:flex;flex-direction:column;align-items:center;gap:2px}
  .picture .row .meta{width:100%;padding:0}
  .picture .row small{font-size:10px;line-height:1.2}
  .picture .row span:not(.warn){font-size:0}
  .picture .row span:not(.warn)::after{content:"已就绪";font-size:11px;color:var(--safe)}
  .picture .row strong{font-size:11px}
  .picture .row button{top:-7px;right:-7px;padding:3px;background:var(--surface);border-radius:50%}
  .tray .info{line-height:1.4}
}
@media(max-height:710px){.tray{max-height:20dvh}}
</style>
