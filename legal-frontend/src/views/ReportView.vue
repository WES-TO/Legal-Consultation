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
import { ElMessage } from 'element-plus'

import MarkdownView from '@/components/MarkdownView.vue'
import { getReport, addFavorite, removeFavorite, checkFavorite } from '@/api/client'
import { useAnalysisStore } from '@/stores/analysis'
import type { ReportDetail } from '@/api/types'

const route = useRoute()
const store = useAnalysisStore()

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

const reportBody = ref<HTMLElement | null>(null)
const pdfBusy = ref(false)

/**
 * 下载 PDF：把渲染后的报告区域截图，再按 A4 宽分页贴进 PDF。
 * 用截图而非 jsPDF 直接写文本 —— 后者要嵌中文字体（几 MB），截图则天然无乱码。
 */
async function downloadPdf() {
  if (!reportBody.value || pdfBusy.value) return
  pdfBusy.value = true
  try {
    const [{ jsPDF }, { default: html2canvas }] = await Promise.all([
      import('jspdf'), import('html2canvas'),
    ])
    const el = reportBody.value
    const canvas = await html2canvas(el, {
      scale: 2,                       // 2 倍分辨率，文字清晰
      useCORS: true,
      backgroundColor: '#ffffff',
      windowWidth: el.scrollWidth,
    })
    const pdf = new jsPDF({ orientation: 'portrait', unit: 'mm', format: 'a4' })
    const pageW = pdf.internal.pageSize.getWidth()
    const pageH = pdf.internal.pageSize.getHeight()
    const imgW = pageW
    const imgH = canvas.height * imgW / canvas.width
    const img = canvas.toDataURL('image/png')
    // 先把整张图按页高切成多段：每页贴同一张图、用负 y 偏移实现"续页"
    let position = 0
    pdf.addImage(img, 'PNG', 0, position, imgW, imgH)
    let remaining = imgH - pageH
    while (remaining > 0) {
      position -= pageH
      pdf.addPage()
      pdf.addImage(img, 'PNG', 0, position, imgW, imgH)
      remaining -= pageH
    }
    pdf.save((archive.value || 'report').replace(/\.md$/, '') + '.pdf')
  } catch (e) {
    ElMessage.error('PDF 生成失败：' + (e instanceof Error ? e.message : String(e)))
  } finally {
    pdfBusy.value = false
  }
}

// ---- 收藏 ----
const favorited = ref(false)
const favBusy = ref(false)
watch(name, async (n) => {
  if (!n) { favorited.value = false; return }
  try { favorited.value = (await checkFavorite(n)).favorited }
  catch { favorited.value = false }
}, { immediate: true })

async function toggleFavorite() {
  if (!name.value || favBusy.value) return
  favBusy.value = true
  try {
    if (favorited.value) {
      await removeFavorite(name.value)
      ElMessage.success('已取消收藏')
    } else {
      await addFavorite(name.value)
      ElMessage.success('已收藏')
    }
    favorited.value = !favorited.value
  } catch (e) {
    ElMessage.error((e as Error).message)
  } finally {
    favBusy.value = false
  }
}
</script>

<template>
  <div class="page">
    <el-card v-loading="loading" shadow="never" class="card">
      <template #header>
        <div class="head-row">
          <b>报告详情</b>
          <div class="head-tools">
            <el-button v-if="name" size="small" :type="favorited ? 'primary' : 'default'" :loading="favBusy" @click="toggleFavorite">
              {{ favorited ? '★ 已收藏' : '☆ 收藏' }}
            </el-button>
            <el-button size="small" :disabled="!markdown" @click="copy">复制</el-button>
            <el-button size="small" :disabled="!markdown" @click="download">下载 .md</el-button>
            <el-button size="small" :loading="pdfBusy" :disabled="!markdown" @click="downloadPdf">下载 PDF</el-button>
          </div>
        </div>
      </template>

      <el-alert v-if="err" type="error" :closable="false" show-icon :title="err" />

      <template v-else-if="markdown">
        <div ref="reportBody" class="report-body">
          <MarkdownView :source="markdown" />
        </div>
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
</style>
