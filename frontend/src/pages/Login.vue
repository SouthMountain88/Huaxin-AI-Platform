<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { useRouter, useRoute } from 'vue-router'
import { User, Lock, Sunny, Moon, CircleCheckFilled } from '@element-plus/icons-vue'
import { useSession, destination } from '../session'
import Mark from '../Mark.vue'
import { environment,official } from '../environment'
import { dark,mode } from '../theme'
import { api } from '../api'
const auth=useSession(),router=useRouter(),route=useRoute()
const register=computed(()=>route.path==='/register')
const name=ref(''), password=ref(''), confirm=ref(''), real=ref(''), number=ref('')
const error=ref(''), busy=ref(false), submitted=ref(false)
watch(register,()=>{error.value='';submitted.value=false;password.value='';confirm.value='';real.value='';number.value=''})
async function submit(){
 if(busy.value)return
 const user=name.value.trim()
 error.value=''
 if(register.value){
   if(!real.value.trim())return error.value='请填写真实姓名'
   if(!/^[A-Za-z0-9_.@-]+$/.test(user))return error.value='用户名可使用字母、数字和 _ . @ -'
   if(number.value.trim()&&!/^[A-Za-z0-9_.@-]+$/.test(number.value.trim()))return error.value='请核对工号格式'
   if(!password.value.trim()||password.value.length<12)return error.value='请设置至少 12 位的密码'
   if(confirm.value!==password.value)return error.value='两次输入的密码不一致'
 }
 if(!user||!password.value)return error.value='请输入账号与密码'
 busy.value=true
 try{
   if(register.value){
     await api.post('/auth/register',{display_name:real.value.trim(),employee_no:number.value.trim()||null,username:user,password:password.value,confirm_password:confirm.value})
     submitted.value=true
   }else{
     await auth.login(user,password.value)
     await router.replace(destination(auth.user,'/') as string)
   }
 }catch(e){error.value=(e as Error).message}
 finally{password.value='';confirm.value='';busy.value=false}
}
</script>
<template>
<main class="access">
 <svg class="ribbons" viewBox="0 0 1600 900" preserveAspectRatio="none" aria-hidden="true">
  <defs><linearGradient id="silk"><stop stop-color="#67abf9"/><stop offset=".45" stop-color="#a2caff"/><stop offset="1" stop-color="#669ae8"/></linearGradient></defs>
  <g fill="none" stroke="url(#silk)">
   <path v-for="i in 42" :key="i" :d="`M-80 ${354+i*10} C 350 ${370+i*3} 390 ${960-i*4} 899 ${688+i*3} S 1340 ${175+i*12} 1690 ${325+i*6}`"/>
  </g>
 </svg>
 <div class="tools"><span v-if="!official">{{environment==='phase5_real'?'真实模型体验':'本地 Mock 环境'}}</span>
 <button type="button" aria-label="切换主题" @click="mode=dark?'light':'dark'"><el-icon><Sunny v-if="dark"/><Moon v-else/></el-icon></button></div>
 <section class="access-card" :class="{signup:register}">
  <div class="signature"><Mark/><strong>华芯 AI</strong></div>
  <div v-if="submitted" class="done" role="status">
    <el-icon><CircleCheckFilled/></el-icon><h1>申请已提交，待审批</h1>
    <p>管理员审批通过后即可使用华芯 AI。<br/>使用申请时的用户名和密码登录，可查看进度。</p>
    <el-button type="primary" @click="router.push('/login')">返回登录</el-button>
  </div>
  <form v-else @submit.prevent="submit">
   <h1>{{register?'员工注册申请':'欢迎登录'}}</h1>
   <div v-if="register" class="pair">
    <div><label for="realname">真实姓名</label><el-input id="realname" v-model="real" placeholder="请输入姓名" maxlength="128" autocomplete="name"/></div>
    <div><label for="employee">员工工号 <small>选填</small></label><el-input id="employee" v-model="number" placeholder="请输入工号" maxlength="64"/></div>
   </div>
   <label for="username">{{register?'用户名':'用户名或工号'}}</label>
   <el-input id="username" v-model="name" autocomplete="username" :prefix-icon="User" :placeholder="register?'字母、数字或 _ . @ -':'请输入用户名或工号'" maxlength="64"/>
   <label for="password">密码</label>
   <el-input id="password" v-model="password" :autocomplete="register?'new-password':'current-password'" type="password" :prefix-icon="Lock" show-password :placeholder="register?'请设置 12–128 位密码':'请输入密码'" maxlength="128"/>
   <template v-if="register">
    <label for="confirm">确认密码</label>
    <el-input id="confirm" v-model="confirm" autocomplete="new-password" type="password" :prefix-icon="Lock" show-password placeholder="请再次输入密码" maxlength="128"/>
   </template>
   <div class="err" role="alert">{{error}}</div>
   <el-button type="primary" native-type="submit" :loading="busy">{{register?'提交申请':'登录'}}</el-button>
   <div class="foot" v-if="register">已有账号？<router-link to="/login">返回登录</router-link></div>
   <div class="foot" v-else>还没有账号？<router-link to="/register">申请注册</router-link></div>
  </form>
 </section>
</main>
</template>
<style scoped>
.access{min-height:100dvh;isolation:isolate;display:grid;place-items:center;position:relative;overflow:hidden;padding:66px 18px;background:radial-gradient(ellipse at 48% 18%,#fff 0,transparent 61%),radial-gradient(ellipse at 2% 85%,#c8ebff,transparent 56%),linear-gradient(135deg,#d5e6ff,#edf6ff 60%,#c5dfff)}
.dark .access{background:radial-gradient(ellipse at 22% 20%,#173663,transparent 65%),linear-gradient(145deg,#0c172b,#12233f)}
.ribbons{position:absolute;inset:0;width:100%;height:100%;opacity:.29;z-index:-1}
.tools{position:absolute;right:3%;top:20px;display:flex;align-items:center;gap:14px;color:var(--body);font-size:13px}
.tools button{display:grid;place-items:center;background:color-mix(in srgb,var(--surface),transparent 28%);width:36px;height:36px;border:1px solid var(--line);border-radius:50%;color:var(--ink);font-size:18px;cursor:pointer}
.access-card{width:min(428px,100%);min-width:0;border-radius:24px;padding:40px 42px 34px;background:color-mix(in srgb,var(--surface) 88%,transparent);border:1px solid color-mix(in srgb,var(--surface),#86abe6 15%);backdrop-filter:blur(22px);box-shadow:0 22px 66px #1b53821c,0 4px 10px #22457708;color:var(--ink)}
.signature,.pair{display:flex;align-items:center;justify-content:center;gap:13px}
.signature strong{font-size:27px;letter-spacing:.5px}
.signature .himc{width:37px;height:50px}
h1{text-align:center;font-size:20px;font-weight:600;margin:22px 0 25px}
label{display:block;margin:17px 0 8px;color:var(--body);font-size:14px;font-weight:500}
.pair>div{flex:1;min-width:0}.pair label{margin-top:0}
small,.foot,.done p{color:var(--muted)}
:deep(.el-input__wrapper){min-height:46px;padding:0 14px;border-radius:11px}
:deep(.el-input__prefix){font-size:17px;color:var(--muted)}
.err{color:var(--el-color-danger);min-height:30px;overflow-wrap:anywhere;padding:6px 0;font-size:13px}
.access-card .el-button{width:100%;height:46px;font-size:16px;border-radius:11px;background:var(--action);color:white;border:0}
.access-card .el-button:hover{filter:brightness(1.1)}
.foot,.done{text-align:center;font-size:14px;margin-top:24px}
.foot a{font-weight:600;margin-left:5px;color:var(--blue);text-decoration:none}
.foot a:hover{text-decoration:underline}
.done p{line-height:1.9;margin:0 0 24px}.done .el-icon{font-size:42px;color:var(--safe)}
.signup{padding-block:26px}.signup h1{margin:14px 0 20px}
@media(max-width:540px){.access-card{padding:26px 23px}.tools{right:18px;top:14px}.access{padding-bottom:36px}.ribbons{width:185%;left:-48%}}
@media(max-height:800px){.signup label{margin:10px 0 5px}.signup :deep(.el-input__wrapper){min-height:40px}.signup .foot{margin-top:15px}.signup h1{margin:10px 0}.access{padding-block:60px 22px}}
</style>
