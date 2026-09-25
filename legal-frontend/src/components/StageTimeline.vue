<script setup lang="ts">
import type { Stage } from '@/stores/analysis'

defineProps<{
  stages: Stage[]
  /** 已用秒数，显示在"模型分析"那一格旁边 */
  elapsed?: number
  running?: boolean
}>()

const ICON: Record<Stage['state'], string> = {
  pending: '○',
  active: '◐',
  done: '●',
  fail: '▲',
}
const COLOR: Record<Stage['state'], string> = {
  pending: 'var(--el-text-color-placeholder)',
  active: 'var(--el-color-primary)',
  done: 'var(--el-color-success)',
  fail: 'var(--el-color-danger)',
}
</script>

<template>
  <div class="timeline">
    <div
      v-for="(s, i) in stages"
      :key="s.key"
      class="row"
      :class="{ active: s.state === 'active' }"
    >
      <span class="icon" :style="{ color: COLOR[s.state] }">{{ ICON[s.state] }}</span>
      <span class="label" :style="{ color: s.state === 'pending' ? COLOR.pending : 'inherit' }">
        {{ s.label }}
      </span>
      <span v-if="s.detail" class="detail">{{ s.detail }}</span>
      <!-- 模型那一格要跑几十秒，必须给个跳动的秒数，否则用户以为卡死了 -->
      <span
        v-if="s.key === 'generating' && s.state === 'active' && running"
        class="timer"
      >
        ⏱ {{ elapsed }}s
      </span>
      <span
        v-if="i < stages.length - 1"
        class="link"
        :class="{ on: s.state === 'done' }"
      />
    </div>
  </div>
</template>

<style scoped>
.timeline {
  display: flex;
  flex-direction: column;
  gap: 2px;
  font-size: 13px;
}
.row {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 5px 10px;
  border-radius: 6px;
  position: relative;
}
.row.active {
  background: var(--el-color-primary-light-9);
}
.icon {
  width: 14px;
  text-align: center;
  font-size: 11px;
}
.label {
  min-width: 104px;
}
.detail {
  color: var(--el-text-color-secondary);
}
.timer {
  color: var(--el-color-primary);
  font-variant-numeric: tabular-nums;
  margin-left: auto;
  font-weight: 600;
}
</style>
