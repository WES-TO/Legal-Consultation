<script setup lang="ts">
import { computed } from 'vue'

import type { Norm } from '@/api/types'

const props = defineProps<{
  norm: Norm
  /** 门槛值。传了就显示"分数 / 门槛"的对比条 */
  threshold?: number
  /** 是否被模型引用（报告里"大前提"那一节的文章） */
  cited?: boolean
}>()

/** 分数条宽度：以门槛的 2 倍为满格，这样"刚过线"和"远超"一眼能分清 */
const barWidth = computed(() => {
  if (props.norm.score == null || !props.threshold) return 0
  return Math.min(100, Math.round((props.norm.score / (props.threshold * 2)) * 100))
})
const overLine = computed(
  () => props.threshold != null && (props.norm.score ?? 0) >= props.threshold,
)
</script>

<template>
  <div class="norm" :class="{ cited }">
    <div class="head">
      <el-tag v-if="cited" type="success" size="small" effect="dark">引用</el-tag>
      <span class="title">《{{ norm.short }}》{{ norm.no }}</span>
      <el-tag v-if="norm.charge" size="small" type="warning" effect="plain">
        {{ norm.charge }}
      </el-tag>
      <span class="id">{{ norm.id }}</span>
      <span v-if="norm.score != null" class="score" :class="{ over: overLine }">
        {{ norm.score }}
      </span>
    </div>

    <el-progress
      v-if="norm.score != null && threshold"
      :percentage="barWidth"
      :stroke-width="4"
      :show-text="false"
      :status="overLine ? 'success' : 'exception'"
      class="bar"
    />

    <!--
      ★ 法条原文由后端注入并逐字返回，前端**只渲染、不生成**。
        这是"物理上不可能编造法条"这条红线在 UI 上的体现。
    -->
    <p class="text">{{ norm.text }}</p>

    <div v-if="norm.tags?.length" class="tags">
      <el-tag v-for="t in norm.tags" :key="t" size="small" type="info" effect="plain">
        {{ t }}
      </el-tag>
    </div>
  </div>
</template>

<style scoped>
.norm {
  border: 1px solid var(--el-border-color-light);
  border-radius: 8px;
  padding: 10px 12px;
  margin-bottom: 8px;
  background: var(--el-bg-color);
}
.norm.cited {
  border-color: var(--el-color-success-light-5);
  background: var(--el-color-success-light-9);
}
.head {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}
.title {
  font-weight: 600;
}
.id {
  color: var(--el-text-color-placeholder);
  font-size: 12px;
  font-family: ui-monospace, monospace;
}
.score {
  margin-left: auto;
  font-variant-numeric: tabular-nums;
  font-weight: 600;
  color: var(--el-color-danger);
}
.score.over {
  color: var(--el-color-success);
}
.bar {
  margin: 6px 0 2px;
}
.text {
  margin: 8px 0 0;
  line-height: 1.75;
  color: var(--el-text-color-regular);
  font-size: 13px;
}
.tags {
  margin-top: 8px;
  display: flex;
  gap: 4px;
  flex-wrap: wrap;
}
</style>
