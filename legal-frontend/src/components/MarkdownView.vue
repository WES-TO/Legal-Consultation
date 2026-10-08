<script setup lang="ts">
import hljs from 'highlight.js'
import 'highlight.js/styles/github.css'
import MarkdownIt from 'markdown-it'
import { computed } from 'vue'

const props = defineProps<{ source: string }>()

/**
 * 报告 Markdown 渲染。
 *
 * ⚠️ `html: false` 是**安全设置，不要改**。
 *    报告里混着模型生成的文本，模型完全可能在结论里吐一段 HTML
 *    （`<script>` / `<img onerror=...>`）。markdown-it 在 html:false 时
 *    会把原始 HTML **转义**而不是执行 —— 这是挡住 XSS 的那一道。
 *    要渲染 HTML 就得先过一遍 sanitizer，现在没这个必要。
 */
const md = new MarkdownIt({
  html: false,
  linkify: true,
  breaks: false,
  highlight(str, lang) {
    if (lang && hljs.getLanguage(lang)) {
      try {
        return hljs.highlight(str, { language: lang }).value
      } catch {
        /* 落到下面返回空串，由默认转义处理 */
      }
    }
    return ''
  },
})

const html = computed(() => md.render(props.source || ''))
</script>

<template>
  <!-- eslint-disable-next-line vue/no-v-html -- 见上方注释：html:false + markdown-it 已转义 -->
  <div class="md" v-html="html" />
</template>

<style scoped>
/*
 * 报告里有大量"｜ 法条 ｜ 要件 ｜"式的表格和长段落，
 * 排版目标是**像一份可以打印出来读的文书**，不是像网页。
 *
 * 层级沿用外壳里那套约定：区块标题 = 字号 + 一根墨线。
 * 于是 h1（2px 墨线）→ h2（1px 细线）→ h3（无线的粗体）三级递降，
 * 和页面卡片头部的处理是同一个语法。
 */
.md {
  line-height: var(--lh-read);
  font-size: var(--fs-base);
  color: var(--ink);
  word-break: break-word;
  /* 阅读栏：一行约 40 个汉字。长文横跨 1100px 会读得很累，也没有文书的样。
     居中而不是靠左 —— 靠左会在卡片右侧留一条刺眼的空白。 */
  max-width: var(--read-w);
  margin-inline: auto;
}

.md :deep(h1) {
  font-size: var(--fs-xl);
  font-weight: 600;
  letter-spacing: 0.01em;
  margin: 0 0 var(--sp-4);
  padding-bottom: var(--sp-2);
  border-bottom: 2px solid var(--ink);
}

.md :deep(h2) {
  font-size: var(--fs-lg);
  font-weight: 600;
  margin: var(--sp-5) 0 var(--sp-3);
  padding-bottom: var(--sp-1);
  border-bottom: 1px solid var(--rule);
  line-height: 1.5;
}

.md :deep(h3) {
  font-size: var(--fs-md);
  font-weight: 600;
  margin: var(--sp-4) 0 var(--sp-2);
  color: var(--ink-2);
}

.md :deep(p) {
  margin: var(--sp-2) 0;
  /* 中文长段落两端对齐更像印刷文书 */
  text-align: justify;
}

.md :deep(blockquote) {
  margin: var(--sp-3) 0;
  padding: var(--sp-3) var(--sp-4);
  background: var(--wash);
  border-left: 2px solid var(--rule-strong);
  color: var(--ink-2);
  border-radius: 0 var(--r-2) var(--r-2) 0;
}

.md :deep(blockquote p) {
  margin: var(--sp-1) 0;
}

.md :deep(hr) {
  border: none;
  border-top: 1px solid var(--rule);
  margin: var(--sp-5) 0;
}

/* 表格：报告的要件表全靠它。横向可滚不要撑破页面；
   只画横线 —— 纸质表格靠横线分组，不靠网格 */
.md :deep(table) {
  border-collapse: collapse;
  width: 100%;
  margin: var(--sp-3) 0;
  font-size: var(--fs-sm);
  display: block;
  overflow-x: auto;
  border-top: 1px solid var(--ink);
  border-bottom: 1px solid var(--ink);
}

.md :deep(th) {
  background: var(--wash);
  font-weight: 600;
  text-align: left;
  white-space: nowrap;
}

.md :deep(th),
.md :deep(td) {
  padding: 7px var(--sp-3);
  vertical-align: top;
  line-height: 1.7;
  border-bottom: 1px solid var(--rule);
}

.md :deep(thead th) {
  border-bottom: 1px solid var(--ink);
}

.md :deep(tbody tr:last-child td) {
  border-bottom: none;
}

.md :deep(ul),
.md :deep(ol) {
  padding-left: 22px;
  margin: var(--sp-2) 0;
}

.md :deep(li) {
  margin: var(--sp-1) 0;
}

/* 行内 code 的样式由全局 style.css 统一给（改版前这里和另外三处
   各写了一套填色 + padding，四套数值互不相同） */

.md :deep(pre) {
  background: var(--wash);
  border: 1px solid var(--rule);
  padding: var(--sp-3);
  border-radius: var(--r-1);
  overflow-x: auto;
}

.md :deep(a) {
  color: var(--ink);
}

.md :deep(strong) {
  font-weight: 600;
}
</style>
