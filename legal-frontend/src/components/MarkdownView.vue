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
 */
.md {
  line-height: 1.9;
  font-size: 14.5px;
  color: var(--el-text-color-primary);
  word-break: break-word;
}

.md :deep(h1) {
  font-size: 21px;
  font-weight: 700;
  margin: 0 0 14px;
  padding-bottom: 10px;
  border-bottom: 2px solid var(--el-color-primary);
}

.md :deep(h2) {
  font-size: 16px;
  font-weight: 600;
  margin: 26px 0 10px;
  padding-left: 10px;
  border-left: 3px solid var(--el-color-primary);
  line-height: 1.4;
}

.md :deep(h3) {
  font-size: 15px;
  font-weight: 600;
  margin: 18px 0 8px;
  color: var(--el-text-color-regular);
}

.md :deep(p) {
  margin: 8px 0;
}

.md :deep(blockquote) {
  margin: 10px 0;
  padding: 10px 14px;
  background: var(--el-fill-color-light);
  border-left: 3px solid var(--el-color-info-light-3);
  color: var(--el-text-color-regular);
  border-radius: 0 4px 4px 0;
}

.md :deep(blockquote p) {
  margin: 4px 0;
}

.md :deep(hr) {
  border: none;
  border-top: 1px dashed var(--el-border-color);
  margin: 22px 0;
}

/* 表格：报告的要件表全靠它，横向可滚不要撑破页面 */
.md :deep(table) {
  border-collapse: collapse;
  width: 100%;
  margin: 12px 0;
  font-size: 13.5px;
  display: block;
  overflow-x: auto;
}

.md :deep(th) {
  background: var(--el-fill-color);
  font-weight: 600;
  text-align: left;
  white-space: nowrap;
}

.md :deep(th),
.md :deep(td) {
  border: 1px solid var(--el-border-color-light);
  padding: 7px 10px;
  vertical-align: top;
  line-height: 1.7;
}

.md :deep(tr:nth-child(even) td) {
  background: var(--el-fill-color-lighter);
}

.md :deep(ul),
.md :deep(ol) {
  padding-left: 22px;
  margin: 8px 0;
}

.md :deep(li) {
  margin: 4px 0;
}

.md :deep(code) {
  background: var(--el-fill-color);
  padding: 1px 5px;
  border-radius: 3px;
  font-size: 0.9em;
}

.md :deep(pre) {
  background: var(--el-fill-color-light);
  padding: 12px;
  border-radius: 6px;
  overflow-x: auto;
}

.md :deep(a) {
  color: var(--el-color-primary);
}

.md :deep(strong) {
  font-weight: 600;
}
</style>
