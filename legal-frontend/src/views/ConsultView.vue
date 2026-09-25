<script setup lang="ts">
import { computed, ref } from 'vue'

import MarkdownView from '@/components/MarkdownView.vue'
import NormCard from '@/components/NormCard.vue'
import StageTimeline from '@/components/StageTimeline.vue'
import { useAnalysisStore } from '@/stores/analysis'
import type { Met } from '@/api/types'

const store = useAnalysisStore()

/**
 * 结果有两种读法，默认给**文书视图**。
 *
 * · 文书视图：渲染后的 Markdown，和 CLI 打印的那份报告一致 —— 从头读到尾，
 *   适合"我要看结论"。报告本身就是按法律文书的结构写的（大前提/小前提/要件/结论）。
 * · 结构化视图：拆成卡片和表格，带分数条和颜色 —— 适合"我要核对过程"，
 *   尤其是要件表里哪个要件判了什么、检索到哪几条。
 */
const view = ref<'doc' | 'structured'>('doc')

const res = computed(() => store.result)
const rej = computed(() => store.rejected)
const analysis = computed(() => res.value?.analysis)
const threshold = computed(() =>
  res.value?.mode === 'criminal' ? 14 : res.value?.mode === 'civil' ? 27 : undefined,
)

const MET: Record<Met, { icon: string; text: string; type: 'success' | 'danger' | 'warning' }> = {
  yes: { icon: '✅', text: '满足', type: 'success' },
  no: { icon: '❌', text: '不成立', type: 'danger' },
  // 「存疑」= 用户没说、无从判断。**不等于不成立** —— 这个区分很重要，别让 UI 把它画成红色
  unclear: { icon: '⚠️', text: '存疑', type: 'warning' },
}

const examples = [
  '房东不退我押金怎么办',
  '实习期间公司不签合同，我该怎么维权',
  '在网上被人造谣骂了，能要求删帖赔偿吗',
  '兼职被拖欠工资，没有书面协议能要回来吗',
  '甲在超市将手机藏匿口袋，未结账欲离开，当场被保安查获',
]

function pick(q: string) {
  store.query = q
}
</script>

<template>
  <div class="wrap">
    <!-- ─────────── 输入区 ─────────── -->
    <el-card shadow="never" class="card">
      <el-input
        v-model="store.query"
        type="textarea"
        :rows="3"
        maxlength="500"
        show-word-limit
        placeholder="用日常语言描述你的问题。事实说得越具体（时间、金额、有没有书面材料），分析越准。"
        @keydown.ctrl.enter="store.run()"
      />
      <div class="controls">
        <el-select v-model="store.mode" style="width: 132px">
          <el-option label="自动判定" value="auto" />
          <el-option label="民事" value="civil" />
          <el-option label="刑事" value="criminal" />
          <el-option label="程序" value="procedure" />
        </el-select>
        <el-select v-model="store.model" style="width: 190px">
          <el-option label="默认模型" value="" />
          <el-option label="qwen2.5:7b-instruct" value="qwen2.5:7b-instruct" />
          <el-option label="qwen2.5:3b-instruct（快一倍，准确率低）" value="qwen2.5:3b-instruct" />
        </el-select>
        <el-button
          type="primary"
          :loading="store.running"
          @click="store.run()"
        >
          {{ store.running ? `分析中 ${store.elapsedTick}s` : '开始分析' }}
        </el-button>
        <span class="hint">Ctrl + Enter 提交</span>
      </div>

      <div class="examples">
        <span class="hint">试试：</span>
        <el-tag
          v-for="q in examples"
          :key="q"
          size="small"
          effect="plain"
          class="ex"
          @click="pick(q)"
        >
          {{ q.slice(0, 14) }}…
        </el-tag>
      </div>
    </el-card>

    <!-- ─────────── 阶段时间线 ─────────── -->
    <el-card v-if="store.stages.some((s) => s.state !== 'pending')" shadow="never" class="card">
      <StageTimeline
        :stages="store.stages"
        :elapsed="store.elapsedTick"
        :running="store.running"
      />
    </el-card>

    <!-- ─────────── 出错 ─────────── -->
    <!-- 标题带上错误码：ANALYSIS_SERVICE_DOWN（分析服务没起，要去启 Python）
         与 GATEWAY_TIMEOUT / STREAM_FAILED（重试即可）处置完全不同，
         只显示 message 的话这两类在界面上长得一样。 -->
    <el-alert v-if="store.error" type="error" :closable="false" show-icon class="card">
      <template #title>
        分析失败
        <el-tag v-if="store.errorCode" type="danger" size="small" effect="dark" class="err-code">
          {{ store.errorCode }}
        </el-tag>
      </template>
      <pre class="err">{{ store.error }}</pre>
    </el-alert>

    <!-- ─────────── 拒答（红线 2） ─────────── -->
    <el-card v-if="rej" shadow="never" class="card reject">
      <template #header>
        <div class="reject-head">
          <el-tag type="info" effect="dark">未覆盖</el-tag>
          <b>{{ rej.message }}</b>
        </div>
      </template>
      <!-- 拒答不是故障，是设计。必须让用户看到"差多少、库里有什么" -->
      <el-descriptions :column="4" border size="small">
        <el-descriptions-item label="检索最高分">{{ rej.detail.top_score }}</el-descriptions-item>
        <el-descriptions-item label="门槛">{{ rej.detail.threshold }}</el-descriptions-item>
        <el-descriptions-item label="还差">
          <b class="gap">{{ rej.detail.gap }}</b>
        </el-descriptions-item>
        <el-descriptions-item label="库里条文数">{{ rej.detail.norm_count }}</el-descriptions-item>
      </el-descriptions>
      <el-progress
        class="reject-bar"
        :percentage="Math.min(100, Math.round(((rej?.detail.top_score ?? 0) / (rej?.detail.threshold || 1)) * 100))"
        :status="'exception'"
        :format="() => `${rej?.detail.top_score ?? '—'} / ${rej?.detail.threshold ?? '—'}`"
      />
      <p class="hint">当前收录：{{ rej.detail.areas.join('、') }}</p>
      <p class="hint">
        {{ rej.hint }} —— 可以到
        <router-link to="/probe">法条库探针</router-link>
        看候选条文和分数。
      </p>
    </el-card>

    <!-- ─────────── 结果 ─────────── -->
    <template v-if="res && analysis">
      <el-card shadow="never" class="card">
        <template #header>
          <div class="head">
            <el-tag type="primary" effect="dark">{{ res.mode_label }}模式</el-tag>
            <span class="hint">{{ res.mode_reason }}</span>
            <el-tag
              :type="res.verdict.passed ? 'success' : 'warning'"
              effect="plain"
              class="right"
            >
              校验闸门：{{ res.verdict.passed ? '通过' : '有告警' }}
            </el-tag>
          </div>
        </template>

        <el-descriptions :column="4" size="small" border>
          <el-descriptions-item label="模型">{{ res.model }}</el-descriptions-item>
          <el-descriptions-item label="耗时">{{ res.meta.elapsed_s }} 秒</el-descriptions-item>
          <el-descriptions-item label="速度">
            {{ res.meta.tok_per_s ?? '—' }} tok/s
          </el-descriptions-item>
          <el-descriptions-item label="把握">
            <el-tag
              size="small"
              :type="analysis.confidence === '高' ? 'success'
                : analysis.confidence === '中' ? 'warning' : 'info'"
            >
              {{ analysis.confidence }}
            </el-tag>
          </el-descriptions-item>
        </el-descriptions>

        <div class="viewbar">
          <el-radio-group v-model="view" size="small">
            <el-radio-button value="doc">文书视图</el-radio-button>
            <el-radio-button value="structured">结构化视图</el-radio-button>
          </el-radio-group>
          <span class="hint">
            {{ view === 'doc'
              ? '和命令行输出的报告一致，从头读到尾'
              : '拆成卡片和表格，便于逐项核对要件与检索分数' }}
          </span>
        </div>

        <el-alert
          v-if="!res.verdict.passed"
          type="warning"
          :closable="false"
          show-icon
          class="mt"
        >
          <template #title>闸门未通过，以下内容请谨慎采信</template>
          <ul class="viol">
            <li v-for="v in res.verdict.violations" :key="v">{{ v }}</li>
          </ul>
        </el-alert>
      </el-card>

      <!-- ───── 文书视图（默认）───── -->
      <el-card v-if="view === 'doc'" shadow="never" class="card">
        <MarkdownView :source="res.markdown" />
      </el-card>

      <!-- ───── 结构化视图 ───── -->
      <template v-else>
      <!-- 大前提 -->
      <el-card shadow="never" class="card">
        <template #header>
          <b>一、大前提：法条原文</b>
          <span class="hint">以下由系统从法条库检索并<b>原文引用，非模型生成</b></span>
        </template>
        <NormCard
          v-for="n in res.cited"
          :key="n.id"
          :norm="n"
          :threshold="threshold"
          cited
        />
        <el-collapse v-if="res.retrieved.length > res.cited.length">
          <el-collapse-item
            :title="`还有 ${(res?.retrieved.length ?? 0) - (res?.cited.length ?? 0)} 条检索到但未被引用`"
          >
            <NormCard
              v-for="n in (res?.retrieved ?? []).filter(
                (x) => !(res?.cited ?? []).some((c) => c.id === x.id),
              )"
              :key="n.id"
              :norm="n"
              :threshold="threshold"
            />
          </el-collapse-item>
        </el-collapse>
      </el-card>

      <!-- 小前提 -->
      <el-card v-if="analysis.facts.length" shadow="never" class="card">
        <template #header><b>二、小前提：案件事实</b></template>
        <el-table :data="analysis.facts" size="small" border>
          <el-table-column prop="id" label="编号" width="70" />
          <el-table-column prop="text" label="事实" />
          <el-table-column prop="aspect" label="类型" width="110" />
        </el-table>
      </el-card>

      <!-- 要件分析 -->
      <el-card v-if="analysis.elements.length" shadow="never" class="card">
        <template #header>
          <b>三、要件分析</b>
          <span class="hint">
            要件出现 <b>❌ 不成立</b> 才否定该罪/该请求；<b>⚠️ 存疑</b> 属事实未明，不据此否定
          </span>
        </template>
        <el-table :data="analysis.elements" size="small" border>
          <el-table-column prop="norm_id" label="法条" width="110" />
          <el-table-column prop="element" label="要件" width="110" />
          <el-table-column label="是否成立" width="96">
            <template #default="{ row }">
              <el-tag :type="MET[row.met as Met]?.type ?? 'info'" size="small">
                {{ MET[row.met as Met]?.icon }} {{ MET[row.met as Met]?.text ?? row.met }}
              </el-tag>
            </template>
          </el-table-column>
          <el-table-column prop="why" label="说明" />
        </el-table>
        <p v-if="analysis.charge" class="charge">
          推导出的罪名：<el-tag type="warning" effect="dark">{{ analysis.charge }}</el-tag>
        </p>
      </el-card>

      <!-- 争议焦点 -->
      <el-card v-if="analysis.issues?.length" shadow="never" class="card">
        <template #header><b>四、争议焦点</b></template>
        <div v-for="(it, i) in analysis.issues" :key="i" class="issue">
          <p class="q">{{ i + 1 }}. {{ it.question }}</p>
          <p v-if="it.side_a" class="side"><b>控方/一方：</b>{{ it.side_a }}</p>
          <p v-if="it.side_b" class="side"><b>辩方/另一方：</b>{{ it.side_b }}</p>
        </div>
      </el-card>

      <!-- 结论 -->
      <el-card shadow="never" class="card">
        <template #header><b>五、结论</b></template>
        <p v-if="analysis.conclusion" class="concl">{{ analysis.conclusion }}</p>
        <p v-else class="hint">系统未给出结论（闸门未通过）。</p>
        <p v-if="analysis.if_not" class="side">
          <b>条件分支：</b>{{ analysis.if_not }}
        </p>
      </el-card>

      <!-- 追问 -->
      <el-card v-if="analysis.need_to_ask?.length" shadow="never" class="card">
        <template #header><b>六、需要您补充的信息</b></template>
        <ol class="asks">
          <li v-for="(q, i) in analysis.need_to_ask" :key="i">{{ q }}</li>
        </ol>
      </el-card>

      </template>
      <!-- 结构化视图结束 -->
    </template>
  </div>
</template>

<style scoped>
.wrap {
  display: flex;
  flex-direction: column;
  gap: 14px;
}
.card {
  border-radius: 10px;
}
.controls {
  display: flex;
  align-items: center;
  gap: 10px;
  margin-top: 12px;
  flex-wrap: wrap;
}
.hint {
  color: var(--el-text-color-secondary);
  font-size: 12px;
}
.examples {
  margin-top: 10px;
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
}
.ex {
  cursor: pointer;
}
.head {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
}
.right {
  margin-left: auto;
}
.reject-head {
  display: flex;
  align-items: center;
  gap: 10px;
}
.gap {
  color: var(--el-color-danger);
}
.reject-bar {
  margin-top: 14px;
}
.err {
  white-space: pre-wrap;
  font-size: 12px;
  margin: 6px 0 0;
}
.err-code {
  margin-left: 8px;
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
}
.mt {
  margin-top: 12px;
}
.viewbar {
  margin-top: 14px;
  display: flex;
  align-items: center;
  gap: 12px;
  flex-wrap: wrap;
}
.viol {
  margin: 6px 0 0;
  padding-left: 18px;
  font-size: 12px;
}
.charge {
  margin: 12px 0 0;
}
.issue {
  padding: 8px 0;
  border-bottom: 1px dashed var(--el-border-color-lighter);
}
.issue:last-child {
  border-bottom: none;
}
.q {
  margin: 0 0 4px;
  font-weight: 600;
}
.side {
  margin: 2px 0;
  font-size: 13px;
  color: var(--el-text-color-regular);
}
.concl {
  font-size: 15px;
  font-weight: 600;
  line-height: 1.8;
  margin: 0;
}
.asks {
  margin: 0;
  padding-left: 20px;
  line-height: 2;
}
.md {
  white-space: pre-wrap;
  font-size: 12px;
  line-height: 1.7;
  max-height: 520px;
  overflow: auto;
  margin: 0;
}
</style>
