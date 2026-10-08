<script setup lang="ts">
import { computed } from 'vue'

/**
 * 分数尺 —— 一把刻度，而不是一根会变色的进度条。
 *
 * 为什么值得换掉 el-progress：这条信息本身就是「一个数值 vs 一条门槛」的比较，
 * 刻度尺和它**同构** —— 过门槛就停在刻线右边，没到就停在左边，
 * "差多少"是看得见的距离。进度条则是把同一件事再编码成"红条/绿条"
 * 让人翻译一遍，还顺带把绿红铺满了整个界面，稀释了真正需要警觉的颜色。
 *
 * ★ 整把尺只在**未达门槛**时才出现朱砂：刻线、刻度、门槛读数一起变红。
 *   达标时整把尺是墨色的 —— 朱砂在全局只有"否定与风险"一个含义，
 *   如果每条法条的刻线都是红的，这个含义就废了。
 */
const props = defineProps<{
  score?: number | null
  threshold?: number | null
}>()

/** 满格 = 门槛的 2 倍，这样"刚过线"和"远超"一眼能分清（沿用改版前的算法） */
const FULL_SCALE = 2

const shown = computed(() => props.score != null && !!props.threshold)

const fillPct = computed(() => {
  if (props.score == null || !props.threshold) return 0
  return Math.min(100, Math.round((props.score / (props.threshold * FULL_SCALE)) * 100))
})

/** 刻线位置。由同一个 FULL_SCALE 推出，改满格定义时刻度不会跑偏 */
const tickPct = computed(() =>
  props.threshold ? (props.threshold / (props.threshold * FULL_SCALE)) * 100 : 0,
)

const over = computed(() => (props.score ?? 0) >= (props.threshold ?? 0))

/** 替掉 el-progress 之后要补回它的 aria —— 有视觉无朗读等于信息丢失 */
const label = computed(() =>
  `检索分数 ${props.score}，门槛 ${props.threshold}，${over.value ? '已过门槛' : '未达门槛'}`,
)
</script>

<template>
  <div v-if="shown" class="ruler" :class="{ over }" role="img" :aria-label="label">
    <div class="track">
      <div class="fill" :style="{ width: `${fillPct}%` }" />
      <div class="tick" :style="{ left: `${tickPct}%` }" />
    </div>
    <div class="legend num">
      <span>0</span>
      <span class="tick-label">门槛 {{ threshold }}</span>
      <span>{{ (threshold ?? 0) * FULL_SCALE }}</span>
    </div>
  </div>
</template>

<style scoped>
.ruler {
  margin: var(--sp-2) 0 2px;
}
.track {
  position: relative;
  height: 5px;
  background: var(--wash);
  border-radius: 1px;
}
.fill {
  height: 100%;
  border-radius: 1px;
  background: var(--cinnabar);
}
/* 过门槛 = 墨色 */
.ruler.over .fill {
  background: var(--ink);
}
/* 刻线伸出色带上下各 3px —— 这是一把尺上的读数，不是装饰 */
.tick {
  position: absolute;
  top: -3px;
  bottom: -3px;
  width: 1px;
  margin-left: -0.5px;
  background: var(--cinnabar);
}
.ruler.over .tick {
  background: var(--ink);
}
.legend {
  display: grid;
  grid-template-columns: 1fr 1fr 1fr;
  margin-top: 3px;
  font-size: var(--fs-xs);
  /* 门槛是个要读的数值，不能用占位符级别的灰 */
  color: var(--ink-3);
}
.legend > :nth-child(2) {
  text-align: center;
}
.legend > :last-child {
  text-align: right;
}
.tick-label {
  color: var(--cinnabar);
}
.ruler.over .tick-label {
  color: var(--ink-3);
}
</style>
