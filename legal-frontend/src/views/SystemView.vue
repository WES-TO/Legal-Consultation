<script setup lang="ts">
/**
 * 系统状态页。
 *
 * ⚠️ 响应是**两层**的：`gateway` 是网关自己，`analysis` 是 Python 分析服务。
 * 必须先判 `analysis.ok` 再读字段，否则服务挂掉时这一页自己先崩。
 */
import { computed, defineAsyncComponent, onMounted, ref } from 'vue'

import { getHealth, type HealthResult } from '@/api/client'
import * as auth from '@/api/auth'
import { ANNOUNCEMENT_VERSION, ANNOUNCEMENT_USER, ANNOUNCEMENT_ADMIN } from '@/content/announcement'

const MarkdownView = defineAsyncComponent(() => import('@/components/MarkdownView.vue'))

/** 公告全文：管理员看管理端版（含「法宝管理」章节），其他人看用户端版 */
const noticeBody = computed(() =>
  auth.role.value === 'admin' ? ANNOUNCEMENT_ADMIN : ANNOUNCEMENT_USER,
)
/** 卡片上的一句话摘要：把 Markdown 标记剥掉取开头 */
const noticeSummary = computed(() => {
  const plain = noticeBody.value
    .replace(/^>\s?/gm, '')
    .replace(/[#*`|>_-]/g, '')
    .replace(/\s+/g, ' ')
    .trim()
  return plain.slice(0, 110) + (plain.length > 110 ? '…' : '')
})
const noticeViewOpen = ref(false)

const h = ref<HealthResult | null>(null)
const err = ref<string | null>(null)

const analysis = computed(() => h.value?.analysis ?? null)
const ollama = computed(() => analysis.value?.ollama ?? null)
const queue = computed(() => analysis.value?.queue ?? null)
const quota = computed(() => analysis.value?.quota ?? null)
const norms = computed(() =>
  Object.entries(analysis.value?.norms ?? {}).map(([k, v]) => ({ k, ...v })),
)

/** 法条库"能回答哪些问题"的名称与覆盖说明（按截图二） */
const NORM_INFO: Record<string, { label: string; laws: string }> = {
  civil: {
    label: '民事',
    laws: '中华人民共和国劳动合同法、中华人民共和国民事诉讼法、中华人民共和国民法典、最高人民法院关于审理民间借贷案件适用法律若干问题的规定',
  },
  criminal: {
    label: '刑事',
    laws: '中华人民共和国刑法、中华人民共和国道路交通安全法',
  },
  procedure: {
    label: '刑事程序',
    laws: '中华人民共和国刑事诉讼法',
  },
}
const normRows = computed(() =>
  norms.value.map((n) => ({
    label: NORM_INFO[n.k]?.label ?? n.k,
    laws: NORM_INFO[n.k]?.laws ?? '—',
    count: n.count,
  })),
)

async function load() {
  err.value = null
  try {
    h.value = await getHealth()
  } catch (e) {
    err.value = e instanceof Error ? e.message : String(e)
  }
}

onMounted(load)
</script>

<template>
  <div class="page">
    <!-- 顶部提示条 -->
    <div v-if="ollama && !ollama.ok" class="notice-bar">
      <span><b>本地部署 Ollama 暂时用不了</b><span class="hint"> 可用其他模型（在咨询页的模型下拉里选云端档）。</span></span>
      <button class="btn" @click="load">刷新</button>
    </div>
    <div v-else class="notice-bar notice-ok">
      <span><b>服务正常</b><span class="hint"> 已就绪，可以开始分析。</span></span>
      <button class="btn" @click="load">刷新</button>
    </div>

    <!-- 更新公告：不依赖分析服务是否正常 —— 服务挂了也应该能查公告 -->
    <section class="panel">
      <div class="panel-head">
        <b>更新公告</b>
        <span class="sub">当前版本 {{ ANNOUNCEMENT_VERSION }}</span>
      </div>
      <div class="panel-body">
        <div
          class="notice-brief"
          role="button"
          tabindex="0"
          title="查看完整公告"
          @click="noticeViewOpen = true"
          @keydown.enter="noticeViewOpen = true"
          @keydown.space.prevent="noticeViewOpen = true"
        >
          <div class="notice-head">
            <span class="notice-title">乐宇法宝 {{ ANNOUNCEMENT_VERSION }} 更新公告</span>
            <span class="notice-more">查看全文 →</span>
          </div>
          <p class="notice-sum">{{ noticeSummary }}</p>
        </div>
      </div>
    </section>

    <el-alert v-if="err" type="warning" :closable="false" show-icon class="card">
      <template #title>分析服务暂时不可用，请稍后再试。</template>
    </el-alert>

    <template v-else-if="analysis && analysis.ok">
      <!-- 卡片一：能回答哪些问题 -->
      <section class="panel">
        <div class="panel-head">
          <b>能回答哪些问题</b>
          <span class="sub">回答范围由法条库决定：库里找得到的对得上法条的才会回答。</span>
        </div>
        <div class="panel-body">
          <div v-for="r in normRows" :key="r.label" class="info-row">
            <span class="row-key">{{ r.label }}</span>
            <span class="row-val">{{ r.laws }} <b>共 {{ r.count }} 条</b></span>
          </div>
          <p class="foot-note">
            不在这个范围内的领域（例如专利申请、公司股权这类本库未收录的），系统会直接拒答而不是硬编 ——
            拒答是设计，不是故障。拿不准的话，可以先用「法条库探针」试一下。
          </p>
        </div>
      </section>

      <!-- 卡片二：现在忙不忙 -->
      <section class="panel">
        <div class="panel-head">
          <b>现在忙不忙</b>
        </div>
        <div class="panel-body">
          <div class="info-row grid-two">
            <div class="cell">
              <span class="cell-key">推理队列</span>
              <span class="cell-val">
                <b :class="queue?.running ? 'busy' : 'idle'">{{ queue?.running ? '占用中' : '空闲' }}</b>
                <span v-if="queue?.waiting" class="hint">正在等 {{ queue.waiting }} 人</span>
              </span>
            </div>
            <div class="cell">
              <span class="cell-key">单次大约</span>
              <span class="cell-val"><b class="num">{{ queue?.per_request_s ?? '—' }} 秒</b><span class="hint">按历史实测算的</span></span>
            </div>
          </div>
          <div class="info-row grid-two">
            <div class="cell">
              <span class="cell-key">云端额度</span>
              <span class="cell-val">
                <template v-if="quota">
                  <b class="num">{{ quota.remaining === null ? '不限' : `今天还剩约 ${quota.remaining} 次（上限 ${quota.limit} 次/天）` }}</b>
                </template>
                <b v-else class="hint">未知</b>
              </span>
            </div>
            <div class="cell">
              <span class="cell-key">推理方式</span>
              <span class="cell-val"><b>本地是免费的，云端是联网的</b><span class="hint">选哪个在咨询页的模型下拉里</span></span>
            </div>
          </div>
          <p class="foot-note">
            由于硬件受限，同时提交会排队。排队时咨询页会显示"前面还有几人、大约多少秒" —— 不必反复点击，重复提交只会让你排得更靠后。
          </p>
        </div>
      </section>
    </template>

    <!-- 分析服务不可用：只给一句友好提示，不再甩后端的技术异常与启动命令 -->
    <el-alert v-else-if="analysis && !analysis.ok" type="warning" :closable="false" show-icon class="card">
      <template #title>分析服务暂时不可用，请稍后再试。</template>
    </el-alert>

    <!-- 公告全文 -->
    <el-dialog
      v-model="noticeViewOpen"
      :title="`乐宇法宝 ${ANNOUNCEMENT_VERSION} 更新公告`"
      width="min(680px, 94vw)"
      align-center
      append-to-body
      class="notice-dialog"
    >
      <div class="notice-full">
        <MarkdownView :source="noticeBody" />
      </div>
    </el-dialog>
  </div>
</template>

<style scoped>
/* 与系统整体「卷宗纸本」一致：浅灰底卡片 + 细线 + 墨色强调 */
.notice-bar {
  display: flex; align-items: center; justify-content: space-between; gap: var(--sp-3);
  background: var(--wash); border: 1px solid var(--rule); border-left: 3px solid var(--ink);
  border-radius: var(--r-2); padding: var(--sp-3) var(--sp-4); margin-bottom: var(--sp-4);
  font-size: var(--fs-sm);
}
.notice-ok { border-left-color: var(--ink-3); }
.btn {
  font: inherit; font-size: var(--fs-xs); line-height: 22px; padding: 2px 10px;
  border: 1px solid var(--rule-strong); border-radius: var(--r-2);
  background: var(--surface); color: var(--ink); cursor: pointer; white-space: nowrap;
}
.btn:hover { background: var(--wash); }
.panel {
  background: var(--surface); border: 1px solid var(--rule); border-radius: var(--r-2);
  margin-bottom: var(--sp-4);
}
.panel-head {
  display: flex; align-items: baseline; gap: var(--sp-3); flex-wrap: wrap;
  padding: var(--sp-3) var(--sp-4); border-bottom: 1px solid var(--rule);
}
.panel-head b { font-size: var(--fs-md); font-weight: 600; }
.panel-head .sub { font-size: var(--fs-xs); color: var(--ink-3); }
.panel-body { padding: var(--sp-2) var(--sp-4) var(--sp-4); }
.info-row {
  display: grid; grid-template-columns: 88px minmax(0, 1fr); gap: var(--sp-3);
  padding: var(--sp-3) 0; border-bottom: 1px solid var(--rule); align-items: start;
}
.info-row:last-of-type { border-bottom: 0; }
.row-key { font-size: var(--fs-sm); font-weight: 600; color: var(--ink); padding-top: 1px; }
.row-val { font-size: var(--fs-sm); line-height: 1.7; color: var(--ink-2); }
.row-val b { color: var(--ink); font-weight: 600; white-space: nowrap; }
.grid-two { grid-template-columns: 1fr 1fr; gap: var(--sp-5); }
.cell { display: grid; grid-template-columns: 72px minmax(0,1fr); gap: var(--sp-2); align-items: start; }
.cell-key { font-size: var(--fs-sm); font-weight: 600; color: var(--ink); }
.cell-val { font-size: var(--fs-sm); line-height: 1.7; }
.cell-val .hint { display: block; font-size: var(--fs-xs); }
.busy { color: var(--cinnabar); }
.idle { color: var(--ink); }
.foot-note {
  margin: var(--sp-3) 0 0; padding: var(--sp-3);
  background: var(--wash); border-left: 3px solid var(--ink); border-radius: var(--r-2);
  font-size: var(--fs-xs); line-height: 1.8; color: var(--ink-2);
}
.mtag {
  display: inline-block; margin: 0 var(--sp-1) var(--sp-1) 0;
  padding: 2px 8px; border: 1px solid var(--rule); border-radius: var(--r-1);
  background: var(--wash); font-size: var(--fs-xs);
}
@media (max-width: 820px) {
  .grid-two { grid-template-columns: 1fr; }
  .info-row { grid-template-columns: 1fr; gap: var(--sp-1); }
}
/* ---- 更新公告卡片 ---- */
.notice-brief {
  cursor: pointer;
  border: 1px solid var(--rule);
  border-left: 3px solid var(--cinnabar);
  border-radius: var(--r-2);
  padding: var(--sp-3) var(--sp-4);
  background: var(--surface);
  transition: background .15s, border-color .15s;
}
.notice-brief:hover { background: var(--wash); border-color: var(--rule-strong); }
.notice-brief:focus-visible { outline: 2px solid var(--ink); outline-offset: 2px; }
.notice-head { display: flex; align-items: baseline; justify-content: space-between; gap: var(--sp-3); }
.notice-title { font-size: var(--fs-sm); font-weight: 600; color: var(--ink); }
.notice-more { font-size: var(--fs-xs); color: var(--cinnabar); white-space: nowrap; }
.notice-sum {
  margin: 6px 0 0; font-size: var(--fs-xs); color: var(--ink-3); line-height: 1.7;
}

/* 公告全文弹窗：与 App.vue 的更新公告同一套排版 */
.notice-full { max-height: 62vh; overflow-y: auto; padding-right: 4px; }
.notice-full :deep(h1) { display: none; }
.notice-full :deep(h2) {
  font-size: var(--fs-md); margin: 18px 0 8px;
  padding-bottom: 4px; border-bottom: 1px solid var(--rule);
}
.notice-full :deep(h2:first-of-type) { margin-top: 4px; }
.notice-full :deep(p), .notice-full :deep(li) { font-size: var(--fs-sm); line-height: 1.85; }
.notice-full :deep(table) { width: 100%; border-collapse: collapse; margin: 8px 0; font-size: var(--fs-xs); }
.notice-full :deep(th), .notice-full :deep(td) { border: 1px solid var(--rule); padding: 6px 8px; text-align: left; vertical-align: top; }
.notice-full :deep(th) { background: var(--wash); font-weight: 600; }
.notice-full :deep(blockquote) {
  margin: 8px 0; padding: 6px 12px; border-left: 3px solid var(--rule-strong);
  color: var(--ink-3); font-size: var(--fs-xs); background: var(--wash);
}
.notice-full :deep(hr) { border: none; border-top: 1px solid var(--rule); margin: 14px 0; }
</style>
