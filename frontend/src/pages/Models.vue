<script setup lang="ts">
import { official } from "../environment"
import { modelName } from '../modelName'
import { ref, computed } from 'vue'
import { ElMessageBox, ElMessage } from 'element-plus'
import { Cpu } from '@element-plus/icons-vue'
import { api, stamp } from '../api'
import { title, num, rate, usePoll } from '../console'
const { data, loading, error, refresh } = usePoll('/admin/models')
const detail = ref<any>(),
  limit = ref(''),
  saving = ref(false),
  probe = ref(''),
  results = ref<Record<string, string>>({})
const list = computed(() => data.value?.items || [])
function open(m: any) {
  detail.value = m
  limit.value = m.max_concurrency?.toString() || ''
}
async function save() {
  const m = detail.value
  if (limit.value && !/^[1-9]\d{0,5}$|^1000000$/.test(limit.value))
    return ElMessage.warning('请填写 1 到 1000000，留空表示继承')
  saving.value = true
  try {
    await ElMessageBox.confirm(
      '并发上限由 ' +
        (m.max_concurrency ?? '继承全局') +
        ' 调整为 ' +
        (limit.value || '继承全局') +
        '，仅影响新请求。',
      '确认调整',
    )
    await api.patch(
      '/admin/models/' + m.model_id + '/limits',
      { max_concurrency: limit.value ? Number(limit.value) : null },
      { headers: { 'If-Match': m.version } },
    )
    detail.value = undefined
    ElMessage.success('已保存，等待下一次准入读取')
    await refresh()
  } catch (e) {
    if (e instanceof Error) {
      ElMessage.error(e.message)
      await refresh()
    }
  } finally {
    saving.value = false
  }
}
async function test(m: any) {
  if (probe.value || m.mode !== 'mock') return
  const id = m.model_id
  probe.value = id
  try {
    await ElMessageBox.confirm(
      '通过本机 Mock 网关发送 1 次固定样本，按当前权限与配额执行，计入调用量和审计。',
      '确认联通测试',
      { confirmButtonText: '开始测试' },
    )
    const res = (await api.post('/admin/models/' + id + '/probe', {}, { timeout: 95000 })).data
    results.value[id] = '联通成功 · ' + res.elapsed_ms + ' ms · ' + res.request_id
    ElMessage.success('联通测试成功')
    await refresh()
  } catch (e) {
    if (e instanceof Error) {
      results.value[id] = '测试失败 · ' + e.message
      ElMessage.error(e.message)
    }
  } finally {
    probe.value = ''
  }
}
</script>
<template>
  <div class="page-head">
    <div>
      <h1>模型管理</h1>
      <p>只读健康检查 · {{ title(list[0]?.mode) }} · 今日数据按上海时间统计</p>
    </div>
    <el-button :loading="loading" @click="refresh">刷新</el-button>
  </div>
  <el-alert v-if="error" type="warning" :title="error + '，保留上次结果'" :closable="false" />
  <div class="model-grid" v-loading="!data && loading">
    <section class="panel model-card" v-for="m of list" :key="m.model_id">
      <div class="row">
        <el-tag
          ><el-icon><Cpu /></el-icon> {{ m.model_type.toUpperCase() }}</el-tag
        ><el-tag :type="error ? 'warning' : m.health.status === 'healthy' ? 'success' : 'warning'">{{
          error ? '过期' : title(m.health.status)
        }}</el-tag>
      </div>
      <h2 class="block">{{ modelName(m.model_id, true, m.display_name) }}</h2>
      <p class="hint">{{ m.model_id }}</p>
      <div class="readings">
        <div>
          <small>今日请求</small><b>{{ m.usage?.count ?? 0 }}</b>
        </div>
        <div>
          <small>已知 Token</small><b>{{ num(m.usage?.tokens) }}</b>
        </div>
        <div>
          <small>成功率</small><b>{{ rate(m.usage?.success, m.usage?.count) }}</b>
        </div>
      </div>
      <dl class="pairs" style="grid-template-columns: 90px 1fr">
        <dt>GPU 归属</dt>
        <dd>GPU {{ m.gpu_indices.join('、') }}</dd>
        <dt>并发 / 上限</dt>
        <dd>{{ num(error ? null : m.active) }} / {{ m.max_concurrency ?? '继承全局' }}</dd>
        <dt>未知用量</dt>
        <dd>{{ m.usage?.unknown ?? 0 }} 笔</dd>
        <dt>上次检查</dt>
        <dd>{{ stamp(m.health.at) }}</dd>
        <dt>API 路径</dt>
        <dd>{{ m.endpoint }}</dd>
      </dl>
      <div class="row wrap block">
        <el-button @click="open(m)">详情与配置</el-button
        ><el-button
          type="primary"
          plain
          :loading="probe === m.model_id"
          :disabled="!!probe || m.mode !== 'mock'"
          @click="test(m)"
          >联通测试</el-button
        >
      </div>
      <p class="hint" style="overflow-wrap: anywhere">{{ results[m.model_id] }}</p>
    </section>
  </div>
  <section class="panel device block">
    <h2>已核实能力 · Phase 2-R</h2>
    <p v-if="!official" class="hint">历史验证结果与当前健康状态分别展示。当前只开放 Mock 主动测试，真实探测未获授权。</p>
    <el-table :data="list"
      ><el-table-column prop="model_id" label="模型" min-width="185" /><el-table-column
        label="上下文 / Token"
        width="154"
        ><template #default="{ row }">{{ row.verified_context }}</template></el-table-column
      >
      <el-table-column label="已验证" min-width="255"
        ><template #default="{ row }">{{
          row.model_type === 'llm'
            ? '普通对话、SSE 最终 usage、Thinking'
            : row.model_type === 'embedding'
              ? '批量输入 · ' + row.verified_dimension + ' 维'
              : '索引、相关性分数、总用量'
        }}</template></el-table-column
      >
      <el-table-column label="仍待核实" min-width="170"
        ><template #default>分词器、模板与截断</template></el-table-column
      ></el-table
    >
  </section>
  <el-drawer title="模型详情" :model-value="!!detail" @close="detail = null" size="min(490px,100vw)">
    <template v-if="detail"
      ><h2>{{ modelName(detail.model_id, true, detail.display_name) }}</h2>
      <dl class="pairs">
        <dt>模型 ID</dt>
        <dd>{{ detail.model_id }}</dd>
        <dt>接口</dt>
        <dd>{{ detail.endpoint }}</dd>
        <dt>模型配置版本</dt>
        <dd>v{{ detail.version }} · {{ detail.observed === detail.version ? '网关已读取' : '待观测' }}</dd>
        <dt>{{official?'支持参数':'参数（Mock）'}}</dt>
        <dd>{{ detail.supported_parameters.join('、') }}</dd>
        <dt>请求 / 输入 / 响应</dt>
        <dd>
          {{ detail.max_body_bytes }} / {{ detail.max_input_bytes }} / {{ detail.max_response_bytes }} 字节
        </dd>
        <dt>模型总超时</dt>
        <dd>{{ detail.total_timeout_seconds }} 秒</dd>
        <dt>单次上限</dt>
        <dd>
          {{
            detail.max_output_tokens
              ? detail.max_output_tokens + ' Token'
              : '批量 ' + detail.max_batch_size
          }}{{ detail.max_top_n ? ' · Top N ' + detail.max_top_n : '' }}
        </dd>
        <dt>模型独占显存</dt>
        <dd>未按进程核实</dd>
      </dl>
      <h2>模型并发上限</h2>
      <p class="hint">仅限制新准入，留空时继承全局上限。</p>
      <el-input class="block" v-model="limit" placeholder="继承全局" />
      <el-button class="block" type="primary" :loading="saving" @click="save">保存上限</el-button></template
    ></el-drawer
  >
</template>
