<script setup lang="ts">
import { computed } from 'vue'
import { stamp } from './api'
import { usePoll } from './console'
import Plot from './Plot.vue'
const p = defineProps<{ span: string; metric: string; peak: boolean; label: string[] }>()
const { data, error } = usePoll('/admin/metrics?range=' + p.span, 60000)
function axis(start: number, end: number, width: number) {
  return Array.from({ length: (end - start) / width }, (_, i) => start + i * width)
}
const stats = computed(() => {
  const d = data.value
  if (!d) return
  const t = axis(d.start, d.end, d.width),
    a = axis(d.traffic_start, d.traffic_end, d.traffic_width)
  const dates = (x: number[]) =>
    x.map((z) =>
      stamp(new Date(z * 1000).toISOString()).slice(
        p.span === '24h' ? 11 : 5,
        p.span === '24h' || x === t ? 16 : 10,
      ),
    )
  const lines: Record<string, any[]> = {},
    models: Record<string, number> = {}
  const traffic: Record<number, any> = {}
  for (const row of d.points) {
    if (!row.gpu_uuid) continue
    const id = 'GPU ' + row.gpu_index,
      k = p.metric + (p.peak ? '_peak' : '_avg')
    lines[id] ??= Array(t.length).fill(null)
    if (row[k] != null)
      lines[id][t.indexOf(+row.ts)] = +(
        row[k] / (p.metric === 'memory_used_bytes' ? 1073741824 : 1)
      ).toFixed(2)
  }
  for (const r of d.traffic) {
    const el = (traffic[r.ts] ??= { count: 0, tokens: null, unknown: 0 })
    el.count += r.count
    el.unknown += r.unknown
    if (r.tokens != null) el.tokens = (el.tokens ?? 0) + Number(r.tokens)
    models[r.model_id] = (models[r.model_id] || 0) + r.count
  }
  return {
    lines,
    models,
    labels: dates(t),
    times: dates(a),
    trend: (k: string) => a.map((z) => traffic[z]?.[k] ?? null),
  }
})
</script>
<template>
  <p class="hint" v-if="error">{{ error }}</p>
  <div class="charts" v-if="stats">
    <Plot
      :name="'GPU ' + label[0] + (peak ? '峰值' : '均值')"
      :unit="label[1]"
      :labels="stats.labels"
      :lines="stats.lines"
    />
    <Plot
      name="API 请求"
      unit="次"
      :labels="stats.times"
      :lines="{ 已结算: stats.trend('count'), 未知用量: stats.trend('unknown') }"
    />
    <Plot
      name="已知 Token 趋势"
      unit="Token"
      :labels="stats.times"
      :lines="{ 已知用量: stats.trend('tokens') }"
    />
    <Plot
      name="模型调用量分布"
      unit="次"
      kind="pie"
      :labels="Object.keys(stats.models)"
      :lines="{ 调用: Object.values(stats.models) }"
    />
  </div>
</template>
