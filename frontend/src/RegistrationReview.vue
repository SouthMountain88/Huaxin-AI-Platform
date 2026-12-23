<script setup lang="ts">
import {ref} from 'vue'
import {storeToRefs} from 'pinia'
import PendingBadge from './PendingBadge.vue'
import {usePending} from './pending'
const notifications=usePending()
const {count:pending}=storeToRefs(notifications)
import {ElMessage,ElMessageBox} from 'element-plus'
import {Refresh,Search} from '@element-plus/icons-vue'
import {api,stamp} from './api'
type Item={id:string;username:string;employee_no:string|null;display_name:string;status:'pending'|'rejected'|'approved';created_at:string;decided_at:string;reviewer:string;reason:string}
const labels={pending:'待审批',approved:'已通过',rejected:'已拒绝'}
const emit=defineEmits<{changed:[]}>()
const open=ref(false),busy=ref(false),loading=ref(false)
const rows=ref<Item[]>([]),selected=ref<string[]>([]),total=ref(0)
const filter=ref('pending'),q=ref(''),page=ref(1),error=ref('')
const path='/admin/registrations'
let seq=0
async function load(n=1){
 const id=++seq, finish=notifications.startRead()
 loading.value=true;error.value='';selected.value=[];page.value=n
 try{
  const {data}=await api.get(path,{params:{page:n,page_size:10,status:filter.value||undefined,q:q.value.trim()||undefined}})
  if(id!==seq)return
  if(!data.items.length&&n>1&&data.total<=10*(n-1)){void load(Math.max(1,Math.ceil(data.total/10)));return}
  rows.value=data.items;total.value=data.total;finish(data.pending)
 }catch(e){if(id===seq){error.value=(e as Error).message;rows.value=[];finish()}}
 finally{if(id===seq)loading.value=false}
}

async function decide(ids:string[],reject=false){
 if(!ids.length||busy.value||loading.value)return
 busy.value=true
 try{
  let reason:string|undefined
  if(reject){
   const answer=await ElMessageBox.prompt('申请人核验密码后可见，请勿填写敏感信息。','拒绝申请',{inputType:'textarea',inputPlaceholder:'填写拒绝原因',inputValidator:v=>!!v?.trim()&&v.trim().length<=240||'请填写 1–240 个字符',confirmButtonText:'确认拒绝',cancelButtonText:'取消'})
   reason=answer.value.trim()
  }else{
   await ElMessageBox.confirm('通过后将创建普通员工账号，授权千问3.8 并继承默认配额。','通过 '+ids.length+' 份申请？',{confirmButtonText:'确认通过',cancelButtonText:'取消'})
  }
  const {data}=await api.post(path+'/review',{ids,decision:reject?'rejected':'approved',reason})
  ElMessage.success(data.changed?'已处理 '+data.changed+' 份申请':'申请已处理')
  emit('changed');await load(page.value)
 }catch(e){if(e instanceof Error){ElMessage.error(e.message);await load(page.value)}}
 finally{busy.value=false}
}
</script>
<template>
 <el-button data-testid="review-open" @click="open=true;load()">注册审批<PendingBadge /></el-button>
 <el-drawer v-model="open" title="注册审批" size="min(860px,100%)" append-to-body destroy-on-close>
  <section class="review">
   <form class="search" @submit.prevent="load()">
    <el-input v-model="q" placeholder="搜索姓名、工号或用户名" maxlength="128" clearable :prefix-icon="Search" @clear="load()"/>
    <el-select v-model="filter" aria-label="审批状态" @change="load()">
     <el-option value="" label="全部状态"/><el-option v-for="(label,key) in labels" :key="key" :label="label" :value="key"/>
    </el-select>
    <el-button native-type="submit" :icon="Refresh">查询</el-button>
   </form>
   <div class="summary"><span>待审批 {{pending??'—'}} · 当前结果 {{total}}</span><el-button type="primary" :loading="busy" :disabled="!selected.length||loading" @click="decide([...selected])">批量通过{{selected.length?' ('+selected.length+')':''}}</el-button></div>
   <div v-if="error" role="alert">{{error}}</div>
   <div v-loading="loading" class="results">
    <article v-for="row in rows" :key="row.id">
     <el-checkbox v-if="row.status==='pending'" v-model="selected" :value="row.id" :aria-label="'选择 '+row.username" :disabled="busy"/>
     <div class="info">
      <strong>{{row.display_name}}</strong><span class="login-name">{{row.username}}</span>
      <p>工号 {{row.employee_no||'未填写'}} · 申请于 {{stamp(row.created_at)}}</p>
      <p v-if="row.reviewer">审批人 {{row.reviewer}} · {{stamp(row.decided_at)}}</p>
      <p v-if="row.reason">拒绝原因：{{row.reason}}</p>
     </div>
     <div v-if="row.status==='pending'" class="buttons">
      <el-button :disabled="busy" @click="decide([row.id],true)">拒绝</el-button>
      <el-button type="primary" plain :disabled="busy" @click="decide([row.id])">通过</el-button>
     </div>
     <el-tag v-else :type="row.status==='approved'?'success':'danger'">{{labels[row.status]}}</el-tag>
    </article>
    <p v-if="!rows.length&&!error&&!loading" class="empty">暂无符合条件的申请</p>
   </div>
   <el-pagination v-if="total>10" layout="prev,pager,next" :pager-count="5" :total="total" :current-page="page" @current-change="load"/>
  </section>
 </el-drawer>
</template>
<style scoped>

.search,.summary,article{display:flex;align-items:center;gap:14px;flex-wrap:wrap}
.search .el-input{flex:1;min-width:185px}.search .el-select{width:130px}
.summary{justify-content:space-between;color:var(--muted);font-size:14px;margin:22px 0 8px}
.results{min-height:90px;margin-bottom:20px}
article{padding:20px 0;border-bottom:1px solid var(--line);align-items:baseline}
.info{flex:1;min-width:0;overflow-wrap:anywhere}.login-name{margin-left:12px;color:var(--body)}
p{margin:7px 0 0;font-size:13px;color:var(--muted);line-height:1.6}.empty{text-align:center;padding:38px 0}
@media(max-width:540px){.search .el-input,.buttons{flex-basis:100%}.buttons{text-align:right}.search .el-select{flex:1}.summary{gap:6px}.summary span{font-size:12px}article{gap:9px;padding:13px 0}}
</style>
