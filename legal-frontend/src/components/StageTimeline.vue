<script setup lang="ts">
import Mark, { type MarkShape, type MarkTone } from '@/components/Mark.vue'
import type { Stage } from '@/stores/analysis'

defineProps<{
  stages: Stage[]
  /** 已用秒数，显示在"模型分析"那一格旁边 */
  elapsed?: number
  running?: boolean
}>()

/**
 * 阶段状态 → 印记。与要件判定的三态**共用同一套标记语汇**
 * （勾=成立/完成，叉=失败，空心圈=未开始，半实心=进行中）：
 * 整个应用只有一套"状况怎么说"的视觉语言，读者学一次就够。
 */
const MARK: Record<Stage['state'], { shape: MarkShape; tone: MarkTone }> = {
  pending: { shape: 'ring', tone: 'rule' },
  active: { shape: 'half', tone: 'ink' },
  done: { shape: 'check', tone: 'ink' },
  fail: { shape: 'cross', tone: 'cinnabar' },
}
</script>

<template>
  <!-- 这确实是一个有先后顺序的流程，所以用 ol：顺序是内容的一部分 -->
  <ol class="timeline">
    <li
      v-for="s in stages"
      :key="s.key"
      class="row"
      :class="{ active: s.state === 'active' }"
    >
      <span class="mark-cell">
        <span
          v-if="stages.length > 1"
          class="stem"
          :class="{ done: s.state === 'done' }"
        />
        <Mark
          class="mark"
          :shape="MARK[s.state].shape"
          :tone="MARK[s.state].tone"
        />
      </span>

      <span class="label" :class="{ dim: s.state === 'pending' }">{{ s.label }}</span>
      <span v-if="s.detail" class="detail">{{ s.detail }}</span>

      <!--
        要跑几十秒的两格（排队、模型）都必须给个**跳动**的秒数，否则用户以为卡死了。

        ★ 排队格尤其重要，甚至比模型格更重要：模型那一格有个明确的"在分析"语义，
          而排队期间画面**完全是静止的** —— 没有秒数在跳，"前面还有 2 人"这句话
          看上去和一句静态说明没区别，用户会去点第二次。
          这一条是 S1.3 的整个目的：把"以为卡死"变成"看得见在动"。
      -->
      <span
        v-if="(s.key === 'generating' || s.key === 'queued') && s.state === 'active' && running"
        class="timer num"
      >
        {{ elapsed }}s
      </span>
    </li>
  </ol>
</template>

<style scoped>
.timeline {
  list-style: none;
  margin: 0;
  padding: 0;
  font-size: var(--fs-sm);
}
/* gap 为 0、靠 padding 撑开：这样相邻两行的连接线能接上 */
.row {
  display: grid;
  grid-template-columns: 14px auto 1fr auto;
  align-items: center;
  column-gap: var(--sp-2);
  padding: 6px 10px;
  border-radius: var(--r-2);
}
.row.active {
  background: var(--el-color-primary-light-9);
}
.mark-cell {
  position: relative;
  display: flex;
  align-items: center;
  justify-content: center;
  height: 100%;
  min-height: 20px;
  background: inherit;
}
/* 连接线贯穿整行；首尾各截掉一半，形成一条干净的流程线 */
.stem {
  position: absolute;
  left: 50%;
  top: -6px;
  bottom: -6px;
  width: 1px;
  margin-left: -0.5px;
  background: var(--rule);
}
.row:first-child .stem {
  top: 50%;
}
.row:last-child .stem {
  bottom: 50%;
}
.stem.done {
  background: var(--rule-strong);
}
/* 印记自身带背景色，把身后的连接线遮住（SVG 是透明的，必须显式遮） */
.mark {
  position: relative;
  background: inherit;
}
.label {
  min-width: 104px;
}
.label.dim {
  color: var(--ink-4);
}
.detail {
  color: var(--ink-3);
  font-size: var(--fs-xs);
}
.timer {
  margin-left: auto;
  color: var(--ink);
  font-weight: 600;
}
</style>
