<script setup lang="ts">
/**
 * 法律智能体桌宠：右下角浮动的小法槌徽章。
 *
 * 纯 SVG 绘制（不引图片资源），配色沿用全站的墨色 + 朱砂：
 * 徽章底用纸色 --wash，槌头用墨色 --ink，槌柄用朱砂 --cinnabar。
 * 轻微上下浮动 + hover 放大，暗示"可以点我"。
 */
const emit = defineEmits<{ (e: 'open'): void }>()
</script>

<template>
  <button
    type="button"
    class="pet"
    title="法宝 · 点我咨询"
    aria-label="打开法宝"
    @click="emit('open')"
  >
    <span class="halo" />
    <svg viewBox="0 0 64 64" class="gavel" role="img" aria-hidden="true">
      <!-- 徽章底 -->
      <circle cx="32" cy="32" r="27" fill="var(--wash, #f5f2ec)" stroke="var(--ink, #1f1d1a)" stroke-width="1.5" />
      <!-- 槌头（斜放的矩形 + 圆角） -->
      <rect x="18" y="18.5" width="25" height="13" rx="2.5"
            transform="rotate(35 30.5 25)" fill="var(--ink, #1f1d1a)" />
      <!-- 槌柄 -->
      <rect x="33" y="31" width="4.5" height="19" rx="2"
            transform="rotate(35 35 40)" fill="var(--cinnabar, #b93a2b)" />
      <!-- 撞击线：三根短促的浅线，表示"敲定" -->
      <path d="M46 17 L50 13 M48.5 21 L53 19 M44 14 L46 9"
            stroke="var(--cinnabar, #b93a2b)" stroke-width="1.6"
            stroke-linecap="round" fill="none" opacity="0.85" />
    </svg>
    <span class="tip">法宝</span>
  </button>
</template>

<style scoped>
.pet {
  position: fixed; right: 26px; bottom: 26px; z-index: 2000;
  width: 62px; height: 62px; padding: 0; cursor: pointer;
  background: transparent; border: none;
  display: grid; place-items: center;
  animation: bob 3.2s ease-in-out infinite;
}
.gavel { width: 100%; height: 100%; display: block; transition: transform .18s ease; }
.pet:hover .gavel { transform: scale(1.08) rotate(-4deg); }
.pet:active .gavel { transform: scale(0.96); }

/* 外圈柔光：呼吸感，不喧哗 */
.halo {
  position: absolute; inset: 0; border-radius: 50%;
  box-shadow: 0 0 0 0 rgba(185, 58, 43, 0.28);
  animation: pulse 3.2s ease-out infinite;
  pointer-events: none;
}
@keyframes bob { 0%, 100% { transform: translateY(0); } 50% { transform: translateY(-5px); } }
@keyframes pulse {
  0% { box-shadow: 0 0 0 0 rgba(185, 58, 43, 0.28); }
  70% { box-shadow: 0 0 0 14px rgba(185, 58, 43, 0); }
  100% { box-shadow: 0 0 0 0 rgba(185, 58, 43, 0); }
}

/* 悬停气泡 */
.tip {
  position: absolute; right: 70px; top: 50%; transform: translateY(-50%);
  white-space: nowrap; font-size: var(--fs-xs, 13px);
  padding: 4px 10px; border-radius: var(--r-2, 6px);
  background: var(--ink, #1f1d1a); color: #fff;
  opacity: 0; pointer-events: none; transition: opacity .16s;
}
.pet:hover .tip { opacity: 1; }

@media (prefers-reduced-motion: reduce) {
  .pet, .halo { animation: none; }
}
</style>
