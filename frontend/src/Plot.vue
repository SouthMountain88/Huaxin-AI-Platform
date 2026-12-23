<script setup lang="ts">
import { dark } from './theme'
import { ref, watch, onMounted, onBeforeUnmount } from 'vue'
import { init, use, type ECharts } from 'echarts/core'
import { BarChart, LineChart, PieChart } from 'echarts/charts'
import { GridComponent, LegendComponent, TooltipComponent } from 'echarts/components'
import { CanvasRenderer } from 'echarts/renderers'
use([BarChart, LineChart, PieChart, GridComponent, LegendComponent, TooltipComponent, CanvasRenderer])
const props = defineProps<{
  name: string
  unit: string
  labels: string[]
  lines: Record<string, any[]>
  kind?: string
}>()
const el = ref<HTMLElement>(),
  empty = ref(false)
let chart: ECharts, observer: ResizeObserver
function render() {
  const style = getComputedStyle(document.documentElement)
  const label = style.getPropertyValue('--muted')
  const palette = [style.getPropertyValue('--blue'), '#05a48f', '#8457df', '#e49831', '#df5469', '#0d99c9']
  const series = Object.entries(props.lines)
  const pie = props.kind === 'pie'
  empty.value = !series.some(([, vs]) => vs.some((v) => v != null && (!pie || Number(v) > 0)))
  const common = {
    textStyle: { fontFamily: 'Microsoft YaHei, sans-serif' },
    animation: false,
    color: palette,
    tooltip: {
      trigger: pie ? 'item' : 'axis',
      confine: true,
      renderMode: 'richText',
      valueFormatter: (v: any) => (v == null ? '—' : v + ' ' + props.unit),
    },
    legend: {
      type: 'scroll',
      bottom: 0,
      icon: 'circle',
      itemWidth: 9,
      itemHeight: 9,
      textStyle: { color: label, fontSize: 11 },
    },
  }
  chart?.setOption(
    empty.value
      ? {}
      : pie
        ? {
            ...common,
            series: [
              {
                type: 'pie',
                radius: ['45%', '71%'],
                center: ['50%', '42%'],
                label: { show: false },
                data: props.labels.map((name, i) => ({ name, value: series[0][1][i] })),
              },
            ],
          }
        : {
            ...common,
            grid: { top: 12, right: 14, bottom: 42, left: 8, containLabel: true },
            xAxis: {
              type: 'category',
              data: props.labels,
              boundaryGap: props.kind === 'bar',
              axisLine: { show: false },
              axisTick: { show: false },
              axisLabel: { color: label, hideOverlap: true, fontSize: 11 },
            },
            yAxis: {
              type: 'value',
              min: 0,
              axisLabel: { color: label, fontSize: 11 },
              splitLine: { lineStyle: { color: style.getPropertyValue('--line'), type: 'dashed' } },
            },
            series: series.map(([name, data]) => ({
              type: props.kind || 'line',
              name,
              data,
              barMaxWidth: 34,
              showSymbol: data.filter((x) => x != null).length <= 12,
              // Short captures may occupy a single bucket between visible axis labels.
              showAllSymbol: true,
              symbol: 'circle',
              symbolSize: 7,
              connectNulls: false,
              lineStyle: { width: 2.3 },
              itemStyle: { borderRadius: [4, 4, 0, 0] },
            })),
          },
    true,
  )
}
onMounted(() => {
  chart = init(el.value!)
  observer = new ResizeObserver(() => chart.resize())
  observer.observe(el.value!)
  render()
})
watch(dark, render,{flush:'post'})
watch(() => [props.lines, props.labels, props.kind], render, { deep: true })
onBeforeUnmount(() => {
  observer.disconnect()
  chart.dispose()
})
</script>
<template>
  <section class="panel plot">
    <h2>
      {{ name }} <small>{{ unit }}</small>
    </h2>
    <div ref="el" style="height: 222px"></div>
    <span class="plot-empty" v-if="empty">该时段暂无有效数据</span>
  </section>
</template>
