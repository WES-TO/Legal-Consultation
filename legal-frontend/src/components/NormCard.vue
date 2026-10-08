<script setup lang="ts">
import { computed } from 'vue'

import ScoreRuler from '@/components/ScoreRuler.vue'
import type { Norm } from '@/api/types'

const props = defineProps<{
  norm: Norm
  /** 门槛值。传了就显示"分数 / 门槛"的对比尺 */
  threshold?: number
  /** 是否被模型引用（报告里"大前提"那一节的文章） */
  cited?: boolean
}>()

const overLine = computed(
  () => props.threshold != null && (props.norm.score ?? 0) >= props.threshold,
)
</script>

<template>
  <div class="norm" :class="{ cited }">
    <div class="head">
      <span class="title">《{{ norm.short }}》{{ norm.no }}</span>
      <!-- 「引用」是被采用，不是"好消息"，所以用墨色不用绿色 -->
      <span v-if="cited" class="chip cited-mark">引用</span>
      <el-tag v-if="norm.charge" size="small" type="warning" effect="dark">
        {{ norm.charge }}
      </el-tag>
      <span class="id num">{{ norm.id }}</span>
      <span
        v-if="norm.score != null"
        class="score num"
        :class="{ under: threshold != null && !overLine }"
      >
        {{ norm.score }}
      </span>
    </div>

    <ScoreRuler :score="norm.score ?? null" :threshold="threshold ?? null" />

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
  border: 1px solid var(--rule);
  border-radius: var(--r-2);
  padding: 10px 12px;
  margin-bottom: var(--sp-2);
  background: var(--surface);
}
/* 被引用的条文在左边压一道墨线（卷宗里"这条被采用了"的旁注） */
.norm.cited {
  border-left: 2px solid var(--ink);
}
.head {
  display: flex;
  align-items: baseline;
  gap: var(--sp-2);
  flex-wrap: wrap;
}
.title {
  font-weight: 600;
}
.cited-mark {
  background: var(--wash);
}
.id {
  color: var(--ink-3);
  font-size: var(--fs-xs);
}
.score {
  margin-left: auto;
  font-weight: 600;
}
/* 未过门槛才是风险，才用朱砂 */
.score.under {
  color: var(--cinnabar);
}
.text {
  margin: var(--sp-2) 0 0;
  line-height: 1.75;
  color: var(--ink-2);
  font-size: var(--fs-sm);
}
.tags {
  margin-top: var(--sp-2);
  display: flex;
  gap: var(--sp-1);
  flex-wrap: wrap;
}
</style>
