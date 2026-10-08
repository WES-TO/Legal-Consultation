<script setup lang="ts">
/**
 * 报告详情。**两种来源**：
 *
 *   /report            → 当前会话刚跑出来的那份（在 Pinia store 里，刷新就没）
 *   /report/<name>     → 历史存档，从后端 `GET /api/v1/reports/{name}` 拉
 *
 * 有了带 name 的路由之后，历史记录页点进来**可以直接分享链接、可以按 F5 刷新**，
 * 而不用把整份 Markdown 塞进 query string。
 */
import { computed, ref, watch } from 'vue'
import { useRoute } from 'vue-router'

import MarkdownView from '@/components/MarkdownView.vue'
import { getReport } from '@/api/client'
import { useAnalysisStore } from '@/stores/analysis'
import type { ReportDetail } from '@/api/types'

const route = useRoute()
const store = useAnalysisStore()
const view = ref<'rendered' | 'raw'>('rendered')

const name = computed(() => (route.params.name as string) || '')

const remote = ref<ReportDetail | null>(null)
const loading = ref(false)
const err = ref('')

watch(
  name,
  async (n) => {
    if (!n) {
      remote.value = null
      err.value = ''
      return
    }
    loading.value = true
    err.value = ''
    try {
      remote.value = await getReport(n)
    } catch (e) {
      err.value = (e as Error).message
      remote.value = null
    } finally {
      loading.value = false
    }
  },
  { immediate: true },
)

/** 有 name 就看存档，没有就看当前会话 —— 两条路都汇到这一个 markdown */
const markdown = computed(() =>
  name.value ? (remote.value?.markdown ?? '') : (store.result?.markdown ?? ''),
)

/** 卡片右上角显示这是哪份存档 */
const archive = computed(() =>
  name.value
    ? name.value
    : store.result?.report_file
      ? store.result.report_file
      : '',
)

function copy() {
  navigator.clipboard.writeText(markdown.value)
}

function download() {
  const blob = new Blob([markdown.value], { type: 'text/markdown' })
  const a = document.createElement('a')
  a.href = URL.createObjectURL(blob)
  a.download = archive.value || 'report.md'
  a.click()
  URL.revokeObjectURL(a.href)
}
</script>

<template>
  <div class="page">
    <el-card v-loading="loading" shadow="never" class="card">
      <template #header>
        <div class="head-row">
          <b>报告详情</b>
          <span v-if="archive" class="hint">
            存档：<span class="num">{{ archive }}</span>
          </span>
          <div class="head-tools">
            <el-radio-group v-model="view" size="small">
              <el-radio-button value="rendered">渲染</el-radio-button>
              <el-radio-button value="raw">Markdown 源码</el-radio-button>
            </el-radio-group>
            <el-button size="small" :disabled="!markdown" @click="copy">复制</el-button>
            <el-button size="small" :disabled="!markdown" @click="download">下载 .md</el-button>
          </div>
        </div>
      </template>

      <el-alert v-if="err" type="error" :closable="false" show-icon :title="err" />

      <template v-else-if="markdown">
        <pre v-if="view === 'raw'" class="raw">{{ markdown }}</pre>
        <MarkdownView v-else :source="markdown" />
      </template>

      <el-empty
        v-else-if="!loading"
        :description="
          name ? '这份存档读不出来' : '还没有报告 —— 先去「法律咨询」提一个问题'
        "
      />
    </el-card>

    <el-card v-if="name" shadow="never" class="card no-print">
      <router-link to="/history">← 返回历史记录</router-link>
    </el-card>
  </div>
</template>

<style scoped>
.head-row {
  display: flex;
  align-items: center;
  gap: var(--sp-2);
  flex-wrap: wrap;
}
.head-tools {
  margin-left: auto;
  display: flex;
  align-items: center;
  gap: var(--sp-2);
}
/* 源码视图：等宽的原始文本，框起来当"原件"看 */
.raw {
  white-space: pre-wrap;
  font-size: var(--fs-xs);
  line-height: 1.75;
  margin: 0;
  padding: var(--sp-3);
  background: var(--wash);
  border: 1px solid var(--rule);
  border-radius: var(--r-1);
  max-height: 70vh;
  overflow: auto;
}
</style>
