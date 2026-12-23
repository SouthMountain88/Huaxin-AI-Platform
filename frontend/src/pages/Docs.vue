<script setup lang="ts">
import { official } from "../environment"
import { onMounted, onBeforeUnmount, ref, computed } from 'vue'
import { CopyDocument } from '@element-plus/icons-vue'
import { api } from '../api'
import { useSession } from '../session'
import { copyText } from '../copy'
import { num } from '../console'
const auth = useSession(),
  data = ref<any>(),
  selected = ref(0),
  example = ref(0),
  error = ref('')
const model = computed(() => data.value?.documentation[selected.value])
const code = computed(() => model.value?.examples[example.value]?.code)
const controller = new AbortController()
onBeforeUnmount(() => controller.abort())
onMounted(async () => {
  try {
    data.value = (
      await api.get('/me/models', { params: { include_examples: true }, signal: controller.signal })
    ).data
  } catch (e) {
    error.value = (e as Error).message
  }
})
function choose(index: number) {
  selected.value = index
  example.value = 0
}
</script>
<template>
  <div class="page-head">
    <div>
      <h1>API 开发文档</h1>
      <p>使用个人 Key 调用已授权的模型，网页和程序共享账号额度</p>
    </div>
    <router-link to="/workspace/api-keys">管理我的 Key →</router-link>
  </div>
  <el-alert v-if="error" :title="error" type="error" :closable="false" />
  <el-skeleton v-else-if="!data" animated />
  <div v-else class="guide">
    <section class="panel start">
      <div class="row wrap">
        <h2>{{ official ? '内网接口' : data.profile === 'local_mock' ? '本地 Mock' : '隔离验证' }} · Base URL</h2>
        <button @click="copyText(data.base_url)">{{ data.base_url }}　复制</button>
      </div>
      <p>
        创建 Key 并选择模型，安全设置环境变量 <code>HUAXIN_API_KEY</code>。请求头使用
        <code>Authorization: Bearer &lt;Key&gt;</code>。可用 <code>GET /v1/models</code> 查看该 Key 的授权。
      </p>
      <small
        >{{ official ? '' : data.profile === 'phase5_real' ? '本次网页体验使用真实模型，API 示例仅供参考。' : '下列示例仅经 Mock 验证。真实隔离联调需单独批准，生产地址待切换后公布。' }}现有 8000 入口不接受个人平台
        Key。</small
      >
    </section>
    <div v-if="auth.user?.role === 'admin'" class="hint">
      管理员可查全部接口。本人调用仍需授权。<router-link to="/admin/models"
        >管理模型与健康检查 →</router-link
      >
    </div>
    <div v-if="!model" class="panel block">尚无可用模型，请联系管理员授权。</div>
    <template v-else>
      <div class="tabs">
        <button
          v-for="(m, i) in data.documentation"
          :key="m.model_id"
          :aria-pressed="i === selected"
          @click="choose(Number(i))"
        >
          {{ m.model_id }}
        </button>
      </div>
      <div class="doc-grid">
        <section class="panel contract">
          <h2>{{ model.display_name }}</h2>
          <b>POST</b><code>{{ model.endpoint }}</code>
          <p>请求参数　{{ model.supported_parameters.join(' · ') }}</p>
          <template v-if="model.model_type === 'llm'">
            <p>
              messages 按顺序传入 role、content 文本。n 仅支持 1。temperature {{ model.temperature.min }}–{{
                model.temperature.max
              }}，top_p {{ model.top_p.min }}–{{ model.top_p.max }}，max_tokens ≤
              {{ num(model.max_output_tokens) }}。
            </p>
            <p>
              普通响应读取 choices[0].message.content。流式从 delta.content 拼接正文，思考单独读取 reasoning
              或 reasoning_content。设置 include_usage 获取流末用量，确认
              [DONE]。中断须关闭流，避免自动重试。
            </p>
          </template>
          <template v-else-if="model.model_type === 'embedding'">
            <p>
              input 可传字符串或最多 {{ model.max_batch_size }} 条文本。按 data[].index
              对应原输入，embedding 为 {{ model.embedding_dimension }} 维。SDK 使用通用
              post，避免额外传入编码参数。
            </p>
          </template>
          <template v-else>
            <p>
              query 为查询文本，documents 最多 {{ model.max_batch_size }} 条。top_n 至少 1，最多
              {{ model.max_top_n }} 且不超过候选数量。results[].index 为原始下标，relevance_score
              为相关性分数。
            </p>
            <p>
              top_n 只控制返回数量。评分文档数以可信 scored_document_count 为准，缺失时保持未知。使用 HTTPX
              或 cURL。
            </p>
          </template>
          <p>
            上下文 {{ num(model.max_context_tokens) }} Token · 输入 {{ num(model.max_input_bytes) }} 字节 ·
            请求体 {{ num(model.max_body_bytes) }} 字节 · 响应 {{ num(model.max_response_bytes) }} 字节 ·
            超时 {{ model.timeout_seconds }} 秒
          </p>
        </section>
        <section class="sample">
          <div>
            <button
              v-for="(v, i) in model.examples"
              :key="v.title"
              :aria-pressed="example === i"
              @click="example = Number(i)"
            >
              {{ v.title }}
            </button>
          </div>
          <div class="row">
            <small>{{
              model.examples[example].lang === 'bash'
                ? 'Bash · cURL 8.3+'
                : 'Python 3 · 安装 openai 与 httpx'
            }}</small
            ><button @click="copyText(code)">
              <el-icon><CopyDocument /></el-icon> 复制代码
            </button>
          </div>
          <pre><code>{{code}}</code></pre>
        </section>
      </div>
    </template>
    <section class="panel block">
      <h2>额度与错误处理</h2>
      <p>
        本人每分钟 {{ data.quota.rpm }} 次，最大并发 {{ data.quota.max_concurrency }}。还受
        Key、模型与平台限制。usage.total_tokens
        为总量，含实际思考开销。按请求编号查询实际、估算或未知用量，在途预留单列。
      </p>
      <p>
        400 检查参数 · 401 检查 Key 状态 · 403 核对模型授权 · 413 缩短输入 · 429 检查频率、并发与额度 ·
        502/503/504 检查上游、服务或超时。先核对调用记录，重新发送可能再次计量。
      </p>
    </section>
  </div>
</template>
<style scoped>
.guide {
  overflow-wrap: anywhere;
  line-height: 1.75;
}
.guide .panel {
  padding: 18px 22px;
}
.guide p {
  margin-top: 10px;
  color: var(--body);
}
.guide small {
  display: block;
  margin-top: 6px;
}
.guide button {
  padding: 7px 10px;
  border: 0;
  border-radius: 6px;
  background: transparent;
  color: var(--body);
  font-size: 13px;
}
.start button,
.tabs button[aria-pressed='true'] {
  background: var(--canvas);
  color: var(--blue);
}
.tabs {
  margin: 20px 0 12px;
  display: flex;
  flex-wrap: wrap;
  gap: 5px;
}
.tabs button {
  font-weight: bold;
  border: 1px solid var(--line);
  background: var(--surface);
}
.doc-grid {
  display: grid;
  grid-template-columns: minmax(290px, 2fr) minmax(0, 3fr);
  gap: 14px;
}
.contract b {
  display: inline-block;
  margin: 10px 10px 0 0;
  font-size: 12px;
  background: #def7ef;
  padding: 1px 7px;
  color: #057564;
  border-radius: 4px;
}
.sample {
  min-width: 0;
  background: #142744;
  color: #ecf4ff;
  border-radius: 11px;
  padding: 15px;
}
.sample button,
.sample small {
  color: #bfceea;
}
.sample button[aria-pressed='true'],
.sample button:hover {
  background: #324b73;
  color: white;
}
.sample .row {
  padding: 6px;
  border-bottom: 1px solid #365078;
}
.sample pre {
  margin: 12px 4px;
  font-size: 13px;
  white-space: pre-wrap;
  overflow: auto;
}
@media (max-width: 900px) {
  .doc-grid {
    grid-template-columns: minmax(0, 1fr);
  }
  .guide .panel {
    padding: 14px;
  }
}
</style>
