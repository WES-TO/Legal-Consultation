<script lang="ts">
/** 印记的形状与色调。导出给调用方约束自己的映射表 ——
    用字面量类型而不是 string，写错了是编译错误而不是空白图形。 */
export type MarkShape = 'check' | 'cross' | 'ring' | 'half'
export type MarkTone = 'ink' | 'cinnabar' | 'muted' | 'rule'
</script>

<script setup lang="ts">
/**
 * 印记 —— 全应用统一的一套标记语汇。
 *
 * 为什么值得单独做一个组件：这套标记要表达的是**整个系统里最重要的语义**
 * （一个要件成不成立）。改版前这里用的是 emoji（✅❌⚠️）和裸字符（◐●▲）——
 * 结果最关键的信息交付给了一个长得像聊天气泡的字符，而且各家系统渲染还不一样。
 *
 * 关键设计：**形状本身携带语义**，不依赖颜色区分 ——
 *   勾 = 成立    叉 = 不成立    空心圈 = 未定
 * 这样即使色觉障碍、或打印成黑白，三种状态依然分得清。
 * 尤其是「存疑」永远是空心圈，**在物理上不可能被误读成否定**。
 *
 * 颜色只做加强：朱砂仅用于否定（见 style.css 的语义约定）。
 * 文本标签由调用方提供，所以这里 aria-hidden。
 */
withDefaults(
  defineProps<{
    shape: MarkShape
    tone?: MarkTone
    size?: number
  }>(),
  { tone: 'ink', size: 12 },
)
</script>

<template>
  <svg
    class="mark"
    :class="`tone-${tone}`"
    :width="size"
    :height="size"
    viewBox="0 0 12 12"
    aria-hidden="true"
    focusable="false"
  >
    <path v-if="shape === 'check'" d="M2.5 6.5 L5 9 L9.5 3.5" />
    <path v-else-if="shape === 'cross'" d="M3 3 L9 9 M9 3 L3 9" />
    <circle v-else-if="shape === 'ring'" cx="6" cy="6" r="3.4" />
    <template v-else>
      <circle cx="6" cy="6" r="3.4" />
      <path class="solid" d="M6 2.6 A3.4 3.4 0 0 1 6 9.4 Z" />
    </template>
  </svg>
</template>

<style scoped>
.mark {
  flex: none;
  fill: none;
  stroke: currentColor;
  stroke-width: 1.6;
  stroke-linecap: round;
  stroke-linejoin: round;
  vertical-align: -1px;
}
.mark .solid {
  fill: currentColor;
  stroke: none;
}
.tone-ink {
  color: var(--ink);
}
.tone-cinnabar {
  color: var(--cinnabar);
}
.tone-muted {
  color: var(--ink-3);
}
.tone-rule {
  color: var(--rule-strong);
}
</style>
