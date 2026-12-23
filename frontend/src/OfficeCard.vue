<script setup lang="ts">
import {computed, onBeforeUnmount, onMounted, ref} from 'vue'
import { ArrowDown, Check, Clock, Download, Loading, MoreFilled, Warning, Document, DataAnalysis, Tickets, PieChart } from '@element-plus/icons-vue'
import {base,details,running,problem,type Job,type Output} from './office'
import {api} from './api'
const props=defineProps<{job:Job,selected:string[],locked:boolean,retried:boolean}>()
const emit=defineEmits<{removed:[],select:[file:Output],read:[file:Output],edit:[],retry:[],resize:[]}>()
const notice=ref('')
const cancelling=ref(false)
const expanded=ref(running(props.job))
const life=new AbortController()
let timer:number|undefined
let sequence=0
const active=computed(()=>running(props.job))
const success=computed(()=>props.job.status==='succeeded'&&props.job.files.length>0)
const stages=computed(()=>props.job.timeline||[])
const completed=computed(()=>success.value?stages.value:stages.value.slice(0,-1))
const phase=computed(()=>stages.value.at(-1))
const failed=computed(()=>!success.value&&!active.value&&props.job.status!=='cancelled')
// Only the concrete output steps already bound by the server can be shown in advance.
const outputs: Record<string,string>={
 'slides.write':'生成并检查幻灯片','slides.pdf':'渲染并检查 PDF',
 'word.write':'生成并检查 Word','pdf.write':'生成并检查 PDF',
}
const upcoming=computed(()=>active.value?(props.job.plan?.steps||[]).flatMap(step=>{
 const label=outputs[step]
 return label&&!stages.value.includes(label)?[label]:[]
}):[])
const status=computed(()=>{
 if(notice.value)return notice.value
 if(cancelling.value)return '正在确认取消'
 if(props.job.status==='queued')return '排队中，等待处理'
 if(active.value)return stages.value.at(-1)||'正在处理'
 if(success.value)return '已完成'
 if(props.job.status==='cancelled')return '已取消'
 return phase.value?phase.value+' · 未完成':'未完成'
})
const summary=computed(()=>{
 const j=props.job
 const n=j.files.length
 const item=n===1?'一份文件':n+' 份文件'
 const count=j.receipts?.[0]?.coverage?.length
 if(j.plan?.formats?.includes("pptx")&&j.plan.formats.includes("docx")&&j.plan.steps?.includes("word.write"))return (count?'已分 '+count+' 批整理材料，':'已')+'生成演示文稿及逐页对应的 Word 参考讲稿。'
 if(count)return '已分 '+count+' 批整理材料，合并生成'+item+'。内容经过归纳，重要细节请与原件核对。' 
 if(j.plan?.inputs.some(f=>f.kind==="answer"))return j.plan.steps?.includes("report.build")?"已根据历史回答整理出"+item+"。":"已将历史回答导出为"+item+"。"
 switch(j.plan?.intent){
  case 'convert':return '已完成文字转写与重排。图片、表格和版式请与原件核对。'
  case 'compute':return '已根据表格数据完成统计，生成'+item+'。'
  case 'edit':return '已另存为修订版，原文件保持不变。'
  case 'rebuild':return '已根据'+j.plan.inputs.length+' 份材料整理出'+item+'。'
  default:return '已按要求生成'+item+'。'
 }
})
const ext=(f:Output)=>f.name.split('.').pop()?.toUpperCase()||''
function icon(f:Output){
 return ({XLSX:DataAnalysis,PPTX:PieChart,PDF:Tickets} as Record<string,typeof Document>)[ext(f)]||Document
}
async function sync(cancel=false){
 if(!active.value||life.signal.aborted||cancelling.value)return
 const id=++sequence
 window.clearTimeout(timer)
 const {signal}=life
 cancelling.value=cancel
 try{
  if(cancel)await api.post(base+'/jobs/'+props.job.id+'/cancel',{}, {signal})
  const latest=await details(props.job.id,signal)
  if(signal.aborted||id!==sequence||latest.id!==props.job.id)return
  notice.value=''
  Object.assign(props.job,latest)
  if(!running(latest))expanded.value=false
  emit('resize')
 }catch(e){
  if(!cancel&&id===sequence&&!signal.aborted&&(e as {status?:number}).status===404){
   life.abort()
   emit('removed')
   return
  }
  if(id===sequence)notice.value=cancel?'取消结果待确认，正在同步':'连接中断，正在重新同步'
 }finally{
  if(id===sequence&&!signal.aborted){
   cancelling.value=false
   if(active.value)timer=window.setTimeout(()=>sync(),notice.value?3500:850)
  }
 }
}
const resume=()=>void sync()
onMounted(()=>{resume();window.addEventListener('online',resume)})
onBeforeUnmount(()=>{life.abort();window.clearTimeout(timer);window.removeEventListener('online',resume)})
async function remove(){
 if(!window.confirm('删除这条任务及它的全部成果？下载链接将失效。原件和历史用量保留。'))return
 try{
  const {data}=await api.delete(base+'/jobs/'+props.job.id,{signal:life.signal})
  if(data.cleanup_pending)window.alert('访问已撤销，物理清理待核对')
  emit('removed')
 }catch(e){if(!life.signal.aborted)window.alert(problem((e as Error).message))}
}
</script>
<template>
<section class="output">
 <header>
  <button class="status" :class="{active,success,failed}" :aria-expanded="expanded" :disabled="!completed.length&&!upcoming.length" @click="expanded=!expanded">
   <el-icon v-if="active && !notice && job.status==='running'" class="office-spinner" aria-hidden="true"><Loading/></el-icon>
   <el-icon v-else aria-hidden="true"><Clock v-if="active"/><Check v-else-if="success"/><Warning v-else/></el-icon>
   <span aria-live="polite">{{status}}</span><el-icon v-if="completed.length||upcoming.length" :class="{turned:expanded}"><ArrowDown/></el-icon>
  </button>
  <button v-if="active" :disabled="cancelling" @click="sync(true)">取消任务</button>
  <el-dropdown v-else trigger="click" @command="remove">
   <button aria-label="任务操作" :disabled="locked"><el-icon><MoreFilled/></el-icon></button>
   <template #dropdown><el-dropdown-menu><el-dropdown-item command="delete" :disabled="locked">删除任务</el-dropdown-item></el-dropdown-menu></template>
  </el-dropdown>
 </header>
 <div v-if="expanded&&(completed.length||upcoming.length)" class="steps">
  <div v-for="(label,i) in completed" :key="i"><el-icon><Check/></el-icon>{{label}}</div>
  <div v-for="span in job.receipts?.[0]?.coverage" :key="span.source+'-'+span.start">材料 {{span.source}} · 字符 {{span.start+1}}–{{span.end}}</div>
  <div v-for="label in upcoming" :key="label" class="upcoming">待处理 · {{label}}</div>
 </div>
 <p v-if="success">{{summary}}</p>
 <div v-else-if="!active" :class="{failure:failed}">
  <p>{{failed?problem(job.error,phase):'本次处理已停止，没有交付新文件。'}}</p>
  <div class="actions" v-if="job.instruction">
   <button v-if="failed&&job.plan&&!retried" :disabled="locked" @click="$emit('retry')">重新生成</button>
   <button :disabled="locked" @click="$emit('edit')">重新编辑</button>
  </div>
 </div>
 <div v-if="success" class="results">
  <div v-for="f in job.files" :key="f.id" class="asset">
   <span class="kind" :class="ext(f)"><el-icon><component :is="icon(f)"/></el-icon></span>
   <div class="description"><b>{{f.name}}</b><small><strong>{{ext(f)}}</strong> · {{f.bytes>=1048576?(f.bytes/1048576).toFixed(1)+' MB':Math.ceil(f.bytes/1024)+' KB'}} · v{{f.version}}</small></div>
   <a :href="f.download" download><el-icon><Download/></el-icon>下载</a>
   <el-dropdown trigger="click" @command="(cmd:string)=>cmd==='read'?$emit('read',f):$emit('select',f)">
    <button :aria-label="'文件操作 '+f.name" :disabled="locked" :class="{chosen:selected.includes(f.id)}"><el-icon><MoreFilled/></el-icon></button>
    <template #dropdown><el-dropdown-menu>
     <el-dropdown-item command="select" :disabled="locked">{{selected.includes(f.id)?'取消引用':'引用并继续修改'}}</el-dropdown-item>
     <el-dropdown-item command="read" :disabled="locked">追问文件内容</el-dropdown-item>
    </el-dropdown-menu></template>
   </el-dropdown>
  </div>
 </div>
</section>
</template>
<style scoped>
.output{line-height:1.7;font-size:15px;max-width:610px;color:var(--body)}
header,.asset,button,a,.steps>div,.kind{display:flex;align-items:center;gap:7px}
header{font-size:13px;color:var(--muted);gap:14px}
button,a{font:inherit;border:none;background:none;cursor:pointer;padding:5px;color:inherit;border-radius:7px;text-decoration:none}
button:disabled{cursor:default}
button:not(:disabled):hover,.chosen{background:var(--tint);color:var(--blue)}
.status{padding-left:0}
.status.active,.actions{color:var(--blue)}
.status.failed{color:var(--el-color-danger)}
.office-spinner{animation:office-spin 1s linear infinite;flex:none;font-size:16px}
@keyframes office-spin{to{transform:rotate(360deg)}}
@media (prefers-reduced-motion:reduce){.office-spinner{animation:none!important}}
.upcoming{color:var(--muted);opacity:.82}
.steps .el-icon{color:var(--safe)}
.status.success>.el-icon:first-child{color:#18966a}
.turned{transform:rotate(180deg)}
.steps{margin:6px 0 12px 7px;padding-left:15px;border-left:2px solid var(--line);font-size:13px;color:var(--muted);line-height:2}
p{margin:6px 0 13px;font-size:16px}
.actions{display:flex;gap:10px;font-size:14px;flex-wrap:wrap}
.actions button{padding:4px 9px;background:var(--tint)}
.actions button+button{background:none}
.actions button:disabled{opacity:.55}
.results{display:grid;gap:8px;max-width:510px}
.asset{background:var(--surface);border:1px solid var(--line);border-radius:13px;padding:11px 12px;gap:10px}
.kind{height:40px;width:36px;justify-content:center;background:var(--tint);color:var(--blue);border-radius:9px;font-size:21px;flex:none}
.XLSX{color:#16a375;background:#15a36e17}.PPTX{color:#e67936;background:#e6793617}.PDF{color:#ea5656;background:#ea565616}
.description{flex:1;min-width:0;line-height:1.5}
b{display:block;font-weight:550;font-size:14px;overflow-wrap:anywhere}
small{color:var(--muted);font-size:12px}strong{font-weight:500}
a{background:var(--tint);color:var(--blue);font-weight:500;font-size:13px;padding:6px 10px;white-space:nowrap}
a:hover{background:var(--blue);color:white}
@media(max-width:560px){.asset{gap:5px;padding:9px 6px}.kind{width:28px;height:34px;font-size:17px}a{padding:6px}b{font-size:13px}}
</style>