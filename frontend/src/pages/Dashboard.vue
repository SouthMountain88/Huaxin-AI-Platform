<script setup lang="ts">
import { computed, ref } from 'vue'
import { Refresh, Cpu, DataLine, Connection, Coin, Monitor } from '@element-plus/icons-vue'
import Trends from '../Trends.vue'
import { stamp } from '../api'
import { num, rate, gib, title, usePoll } from '../console'
const { data: d, error, refresh, loading } = usePoll('/admin/dashboard')
const mon = computed(() => d.value?.monitor || {})
const host = computed(() => mon.value.host)
const stale = computed(
  () => !!error.value || ['stale', 'error', 'unavailable', 'empty'].includes(mon.value.status),
)
const labels: Record<string, string> = {
  ok: '采集正常',
  partial: '部分指标不可用',
  empty: '未采集',
  unavailable: '采集器不可用',
  stale: '数据过期',
  error: '采样中断',
}
const kpis = computed(() => {
  const m = mon.value,
    cards: any[] = m.cards || [],
    rows: any[] = Object.values(d.value?.usage || {})
  const sum = (k: string) => rows.reduce((n, r) => n + Number(r[k] || 0), 0)
  const memory = (k: string) =>
    cards.length &&
    cards.length === m.gpu_count &&
    cards.every((c) => c[k] != null && !c.stale) &&
    !stale.value
      ? gib(cards.reduce((n, c) => n + c[k], 0))
      : '—'
  const healthy = Object.values(m.health || {}).filter((v: any) => v.status === 'healthy').length
  return [
    {
      icon: Cpu,
      label: '物理 GPU',
      value: stale.value ? '—' : num(m.gpu_count, ' 张'),
      hint: '总显存 ' + memory('memory_total_bytes'),
    },
    { icon: Monitor, label: '显存占用', value: memory('memory_used_bytes'), hint: '按物理设备去重' },
    {
      icon: Connection,
      label: '活跃请求 / 全局并发',
      value: (error.value ? '—' : num(m.gateway?.global)) + ' / ' + num(d.value?.limit),
      hint:
        '正常模型 ' +
        (stale.value || !Object.values(m.health || {}).some((v: any) => v.status !== 'unchecked')
          ? '—'
          : healthy) +
        ' / 3',
    },
    {
      icon: DataLine,
      label: '今日已结算请求',
      value: num(sum('count')),
      hint: '成功率 ' + rate(sum('success'), sum('count')),
    },
    {
      icon: Coin,
      label: '今日已知 Token',
      value: rows.some((r) => r.tokens != null) ? num(sum('tokens')) : '—',
      hint: '未知计量 ' + sum('unknown') + ' 笔',
    },
  ]
})
const cards = computed(() =>
  Array.from(new Set([0, 1, 2, 3, ...(mon.value.cards || []).map((x: any) => x.gpu_index)])).map((i) => ({
    index: i,
    g: (mon.value.cards || []).find((x: any) => x.gpu_index === i),
    assignment:
      Object.entries(d.value?.assignments || {})
        .filter(([, a]: any) => a.includes(i))
        .map(([id]) =>
          id.includes('embedding') ? 'Embedding' : id.includes('reranker') ? 'Reranker' : '千问3.8（27B FP8）',
        )
        .join(' + ') || (i === 3 ? '预留算力' : '未分配'),
  })),
)
const span = ref('24h')
const metric = ref('utilization_pct')
const metrics: Record<string, string[]> = {
  utilization_pct: ['计算利用率', '%'],
  memory_used_bytes: ['显存占用', 'GiB'],
  temperature_c: ['温度', '°C'],
  power_w: ['功耗', 'W'],
}
const peak = ref(false)
</script>
<template>
  <div class="page-head">
    <div>
      <h1>算力总览</h1>
      <p>
        {{ title(mon.mode) }} · {{ error ? '连接失败，保留上次数据' : labels[mon.status] || '读取中' }} ·
        {{ stamp(mon.at) }} <span v-if="!mon.gateway"> · 网关并发未采集</span>
      </p>
    </div>
    <el-button :icon="Refresh" :loading="loading" @click="refresh">刷新</el-button>
  </div>
  <el-alert
    type="warning"
    v-if="error || mon.persist === 'failed' || mon.dropped"
    :closable="false"
    :title="error || '历史写入中断或存在缺口，请核查采集器'"
  />
  <div class="kpis">
    <section class="panel kpi" v-for="k in kpis" :key="k.label">
      <span
        >{{ k.label }}<el-icon><component :is="k.icon" /></el-icon></span
      ><strong>{{ d ? k.value : '—' }}</strong
      ><small>{{ d ? k.hint : '读取中' }}</small>
    </section>
  </div>
  <div class="section-title">
    <h2>GPU 资源</h2>
    <small
      >配置归属 · {{ mon.mode === 'local' ? '本机设备无服务绑定' : 'GPU 2 共享' }} ·
      {{ mon.interval || 5 }} 秒采样</small
    >
  </div>
  <div class="devices">
    <section v-for="{ g, index, assignment } of cards" :key="index" class="panel device" :class="{reserved:assignment==='预留算力'}">
      <div class="row">
        <b>GPU {{ index }}</b
        ><small>{{ g?.gpu_name || '未采集' }}</small>
      </div>
      <div class="assigned">{{ mon.mode === 'local' ? '本机开发设备' : assignment }}</div>
      <div class="row">
        <small>显存已用 / 总量</small><b>{{ gib(g?.memory_used_bytes) }} / {{ gib(g?.memory_total_bytes) }}</b>
      </div>
      <div class="track"><i v-if="g?.memory_pct != null" :style="{ width: g.memory_pct + '%' }" /></div>
      <div class="readings">
        <div
          v-for="s in [
            ['计算利用率', num(g?.utilization_pct, '%')],
            ['温度', num(g?.temperature_c, ' °C')],
            ['功耗', num(g?.power_w, ' W')],
          ]"
        >
          <small>{{ s[0] }}</small
          ><b>{{ s[1] }}</b>
        </div>
      </div>
      <details v-if="g">
        <summary>
          {{ stale || g.stale ? '已过期 · ' : '' }}{{ stamp(g.at).slice(11) }} ·
          {{ g.processes == null ? '进程不可用' : g.processes.length + ' 个计算进程' }}
        </summary>
        <small
          >{{ g.gpu_uuid }}<br />控制器活动率 {{ num(g.controller_pct, '%') }} · 功耗上限
          {{ num(g.power_limit_w, ' W') }}<br />{{ stamp(g.at) }}</small
        >
        <p v-for="p in g.processes">PID {{ p.pid }} · {{ gib(p.used_bytes) }}</p>
      </details>
    </section>
  </div>
  <section class="panel host">
    <div>
      <b>{{ host?.hostname || '主机未采集' }}</b
      ><small>{{ host?.cpu_name }} · {{ num(host?.logical, ' 核') }}</small
      ><small>{{ host?.stale || stale ? '已过期 · ' : '' }}{{ stamp(host?.at) }}</small>
    </div>
    <div
      v-for="a in [
        [
          'CPU',
          num(host?.cpu_pct, '%'),
          host
            ? '运行 ' +
              Math.floor(host.uptime_s / 86400) +
              ' 天 ' +
              Math.floor((host.uptime_s / 3600) % 24) +
              ' 小时'
            : '—',
        ],
        [
          '内存 · 可用 ' + gib(host?.memory_available_bytes),
          num(host?.memory_pct, '%'),
          gib(host?.memory_used_bytes) + ' / ' + gib(host?.memory_total_bytes),
        ],
        [
          '磁盘 ' + (host?.disk_mount || ''),
          num(host?.disk_pct, '%'),
          gib(host?.disk_used_bytes) + ' / ' + gib(host?.disk_total_bytes),
        ],
      ]"
    >
      <small>{{ a[0] }}</small
      ><b>{{ a[1] }}</b
      ><small>{{ a[2] }}</small>
    </div>
  </section>
  <div class="section-title">
    <h2>资源与调用趋势</h2>
    <div class="seg">
      <button v-for="s in ['24h', '7d', '30d']" :class="{ chosen: span === s }" @click="span = s">
        {{ s === '24h' ? '24 小时' : s.slice(0, -1) + ' 天' }}
      </button>
    </div>
  </div>
  <div class="row wrap">
    <div class="seg">
      <button v-for="(v, k) in metrics" :class="{ chosen: metric === k }" @click="metric = k">
        {{ v[0] }}
      </button>
    </div>
    <el-checkbox v-model="peak">显示峰值</el-checkbox>
  </div>
  <Trends :key="span" :span="span" :metric="metric" :peak="peak" :label="metrics[metric]" />
</template>
