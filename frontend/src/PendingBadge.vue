<script setup lang="ts">
import { computed } from 'vue'
import { usePending } from './pending'
const pending = usePending()
const hint = computed(() => pending.unavailable ? '待审批数量暂不可用' : '待审批 ' + pending.count + ' 条')
</script>

<template>
  <span v-if="pending.label" class="pending-badge" role="status" :title="hint" :aria-label="hint"
    :class="{ unavailable: pending.unavailable }">{{ pending.label }}</span>
</template>

<style scoped>
.pending-badge {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  flex: none;
  min-width: 19px;
  height: 19px;
  padding: 0 5px;
  margin-left: 7px;
  border-radius: 12px;
  color: white;
  background: #ce273c;
  font: 600 12px/1 system-ui, sans-serif;
  font-variant-numeric: tabular-nums;
}
nav .pending-badge { margin-left: auto }
.dark .pending-badge { background: #d62d45 }
.pending-badge.unavailable { background: var(--muted); color: var(--surface) }
</style>
