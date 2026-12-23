<script setup lang="ts">
import { ElImage } from 'element-plus'
import { ref, onMounted, onBeforeUnmount } from 'vue'
import { api } from './api'
const props = defineProps<{ conversation:string; file:string }>()
const box = ref<HTMLElement>()
const src = ref('')
const failed = ref(false)
const controller = new AbortController()
let observer: IntersectionObserver
onMounted(()=>{
  observer = new IntersectionObserver(async entries=>{
    if (!entries.some(e=>e.isIntersecting)) return
    observer.disconnect()
    try {
      const {data}=await api.post('/playground/conversations',{action:'preview',id:props.conversation,file:props.file},{signal:controller.signal})
      if (!controller.signal.aborted) src.value=data.image
    } catch { failed.value=true }
  })
  observer.observe(box.value!)
})
onBeforeUnmount(()=>{observer?.disconnect();controller.abort();src.value=''})
</script>
<template>
  <span ref="box" class="private-image">
    <el-image v-if="src" :src="src" fit="cover" style="width:76px;height:56px;border-radius:6px" alt="查看已发送图片" :preview-src-list="[src]" preview-teleported />
    <small v-else>{{failed?'预览不可用':'加载图片…'}}</small>
  </span>
</template>
<style scoped>
.private-image{display:inline-flex;align-items:center;min-width:76px;min-height:56px;margin-right:8px;vertical-align:middle}
</style>
