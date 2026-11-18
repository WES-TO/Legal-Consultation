<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'

import Mark, { type MarkShape, type MarkTone } from '@/components/Mark.vue'
import MarkdownView from '@/components/MarkdownView.vue'
import NormCard from '@/components/NormCard.vue'
import ScoreRuler from '@/components/ScoreRuler.vue'
import StageTimeline from '@/components/StageTimeline.vue'
import { useAnalysisStore } from '@/stores/analysis'
import { listModels, extractDocument } from '@/api/client'
import { ElMessage } from 'element-plus'
import type { Met, ModelInfo, ModelsResult } from '@/api/types'

const store = useAnalysisStore()

/**
 * 模型清单。**从后端拉，不在前端写死**（原来这里硬编码了默认/7b/3b 三项）。
 *
 * 拉不到（没登录、网关没起）时保持为 null —— 下拉里就只剩"默认模型"这一项，
 * 而不是显示一堆可能跑不了的名字。**宁可少给选项，不要给假的选项**：
 * 选了跑不了的模型，用户的体验是"点了没反应"，看不出是这个原因。
 */
const catalog = ref<ModelsResult | null>(null)

onMounted(async () => {
  try {
    catalog.value = await listModels()
  } catch {
    /* 目录拿不到不影响分析：`store.model` 留空串 = 用服务端默认 */
  }
})

/**
 * 第一行：模型名 + **不会变的**代价说明（要不要钱、是不是思考档）。
 * 秒数不写在这儿 —— 那是当下的实测值，由后端从评测结果里现算。
 */
function optionLabel(m: ModelInfo): string {
  return m.label
}

/**
 * 第二行：**什么时候该选它** + 大概多久。
 *
 * ★ 只留这两样，**刻意不显示通过率之类的指标**：用户在这一步要做的决定是
 *   "我该选哪个档次"，不是评估模型。指标一多，选择就变成了阅读。
 *   质量的差别已经写在话里了（"答得反的概率明显更高"），比一个分数更好懂。
 * ★ 耗时优先取评测实测值；本地模型还没跑过评测时退回审计里的 EMA
 *   （`local_per_request_s`）—— 两个都是现算的，没有写死的数字。
 */
function optionDetail(m: ModelInfo): string {
  const parts = [m.note]
  const sec = m.measured?.elapsed_med
    ?? (m.provider === 'ollama' ? catalog.value?.local_per_request_s : null)
  if (sec != null) parts.push(`约 ${sec} 秒/次`)
  return parts.filter(Boolean).join(' ｜ ')
}

/** 补充信息的输入框内容。不直接绑 store.query ——
 *  两个框各自干什么必须分得清楚：上面那个是**本次要问的事**，
 *  这个是**对已有问题的补充**。合成一个框的话，用户会分不清
 *  自己到底在改旧问题还是提新问题。 */
const supplement = ref('')

/** 文件上传：解析后把正文追加到对应输入框，用户看得见、可再编辑。 */
const parsing = ref<'main' | 'supplement' | ''>('')
const dragOver = ref<'main' | 'supplement' | ''>('')
const mainFileInput = ref<HTMLInputElement | null>(null)
const suppFileInput = ref<HTMLInputElement | null>(null)

/** 接收一个文件（点选或拖入都走这里） */
async function acceptFile(file: File | undefined, target: 'main' | 'supplement') {
  if (!file || parsing.value) return
  parsing.value = target
  try {
    const r = await extractDocument(file)
    if (!r.text.trim()) {
      ElMessage.warning('这个文件里没读到文字（扫描版 PDF 需先 OCR）')
      return
    }
    const block = `\n\n【上传文件：${r.source}】\n${r.text.trim()}`
    if (target === 'main') {
      store.query = (store.query.trim() + block).slice(0, 10000)
    } else {
      supplement.value = (supplement.value.trim() + block).slice(0, 10000)
    }
    ElMessage.success(`已读取 ${r.fmt} 文件「${r.source}」，内容已加入输入框`)
  } catch (err) {
    ElMessage.error(err instanceof Error ? err.message : '文件读取失败')
  } finally {
    parsing.value = ''
  }
}

function onPickFile(e: Event, target: 'main' | 'supplement') {
  const input = e.target as HTMLInputElement
  const file = input.files?.[0]
  input.value = '' // 允许重复选同一个文件
  acceptFile(file, target)
}

/** 拖入：dragover 必须 preventDefault 才会触发 drop；用计数器防子元素进出抖动 */
function onDragEnter(e: DragEvent, target: 'main' | 'supplement') {
  e.preventDefault()
  dragOver.value = target
}
function onDragLeave(e: DragEvent, target: 'main' | 'supplement') {
  e.preventDefault()
  // 拖过子元素（textarea / 按钮）也会触发 dragleave，别把高亮清掉
  const zone = e.currentTarget as HTMLElement | null
  if (zone && e.relatedTarget instanceof Node && zone.contains(e.relatedTarget)) return
  if (dragOver.value === target) dragOver.value = ''
}
function onDrop(e: DragEvent, target: 'main' | 'supplement') {
  e.preventDefault()
  dragOver.value = ''
  acceptFile(e.dataTransfer?.files?.[0], target)
}

/** 把报告正文存成本地 .md。Blob + a[download]，**不经后端** ——
 *  报告就在内存里，为一个下载再跑一趟网络没道理。 */
function downloadMarkdown() {
  const md = res.value?.markdown
  if (!md) return
  const url = URL.createObjectURL(new Blob([md], { type: 'text/markdown;charset=utf-8' }))
  const a = document.createElement('a')
  a.href = url
  a.download = res.value?.report_file ?? '法律咨询-报告.md'
  a.click()
  URL.revokeObjectURL(url)
}

/**
 * 保存为 PDF：走浏览器自带的打印，在打印对话框里选「另存为 PDF」。
 *
 * ★ 为什么不在**服务端**生成：那要装 weasyprint / 无头浏览器之类
 *   几百 MB 的东西，与本项目「只装 httpx + jieba、拷到别的机器就能跑」
 *   直接冲突。而报告本来就是要打印出来读的文书 ——
 *   `style.css` 里的 `@media print` 早就写好了（隐页头页脚、
 *   卡片不跨页断开），要不然那段样式就没有用处。
 */
function savePdf() {
  window.print()
}

/** 补充后重跑。
 *  ★ 把补充内容**拼进案由本身**（不是另开一个字段）：
 *     报告、历史记录、审计里记的都是 query 这一个东西，
 *     另开字段会出现“报告里看不到当时到底问了什么”。
 *     而且合并后用户在输入框里看得到完整的问题，下一次还能直接改。 */
async function rerunWithSupplement() {
  const extra = supplement.value.trim()
  if (!extra || store.running) return
  store.query = `${store.query.trim()}

补充：${extra}`
  supplement.value = ''
  await store.run()
}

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
// ★ 门槛**只能由后端给**：store.threshold 来自 SSE 的 retrieved / rejected 事件。
//   原先这里写死 `criminal ? 14 : civil ? 27`，而刑事门槛早就重标成 26.5 ——
//   刻度尺上的门槛线一直画在错的位置（画得比真实门槛低一截），
//   而且**看不出是错的**：一个写死的数字不会跟着标定变。
//   门槛是按语料标定的（BM25 标尺随库规模变），前端唯一能做的就是别复制它。
const threshold = computed(() => store.threshold ?? undefined)

/**
 * 三态 → 印记。
 *
 * ★ 「存疑」= 用户没说、无从判断，**不等于不成立**。
 *   这个区分是整个系统的立身之本，所以它在视觉上必须是**空心圈**（未定），
 *   而不是拟一个偏负面的颜色。空心圈在黑白打印和色觉障碍下依然读得出来。
 */
const MET: Record<Met, { shape: MarkShape; tone: MarkTone; text: string }> = {
  yes: { shape: 'check', tone: 'ink', text: '满足' },
  no: { shape: 'cross', tone: 'cinnabar', text: '不成立' },
  unclear: { shape: 'ring', tone: 'muted', text: '存疑' },
}

/** 示例问题池：每次刷新随机抽 5 条，避免每次都看到同样几个 */
const EXAMPLE_POOL = [
  '房东不退我押金怎么办',
  '实习期间公司不签合同，我该怎么维权',
  '在网上被人造谣骂了，能要求删帖赔偿吗',
  '兼职被拖欠工资，没有书面协议能要回来吗',
  '甲在超市将手机藏匿口袋，未结账欲离开，当场被保安查获',
  '借了钱对方一直不还，没有借条能起诉吗',
  '公司辞退我不给赔偿，说是我主动离职怎么办',
  '网购商品与描述严重不符，能要求退货退款吗',
  '邻居装修噪音扰民，能要求停止吗',
  '交通事故对方全责但拒不赔偿，怎么维权',
  '劳动合同到期公司不续签，有补偿吗',
  '朋友圈被同事造谣，能要求删除并赔礼道歉吗',
  '房东提前收回房子，违约金怎么算',
  '在群里被人辱骂，能追究法律责任吗',
  '被人造谣后如何要求对方删除并赔偿损失',
  '下班途中发生交通事故，能算工伤吗',
  '公司不交社保，我能要求补缴吗',
  '试用期被辞退，有赔偿吗',
  '房东涨租金是否合理，我能拒绝吗',
  '借条过期了还能起诉吗',
  '网购被骗了钱，怎么追回',
]

const examples = ref<string[]>([])
function shuffleExamples() {
  const pool = [...EXAMPLE_POOL]
  for (let i = pool.length - 1; i > 0; i--) {
    const j = Math.floor(Math.random() * (i + 1))
    ;[pool[i], pool[j]] = [pool[j], pool[i]]
  }
  examples.value = pool.slice(0, 5)
}
shuffleExamples() // 组件创建（含网页刷新）时抽一次

function pick(q: string) {
  store.query = q
}
</script>

<template>
  <div class="page">
    <!-- ─────────── 输入区 ─────────── -->
    <el-card shadow="never" class="card">
      <!-- 说明写在**常驻的标签行**里，而不是塞进 placeholder：
           placeholder 一打字就没了，而"事实越具体越准"这句话恰恰要在
           用户开始打字之后才最有用 -->
      <div class="field-head">
        <span class="field-label">案由</span>
        <span class="hint">
          用日常语言描述你的问题。事实说得越具体（时间、金额、有没有书面材料），分析越准。
        </span>
      </div>
      <div
        class="drop-zone" :class="{ 'drag-over': dragOver === 'main' }"
        @dragenter="onDragEnter($event, 'main')"
        @dragover.prevent
        @dragleave="onDragLeave($event, 'main')"
        @drop="onDrop($event, 'main')"
      >
        <el-input
          v-model="store.query"
          type="textarea"
          :rows="5"
          maxlength="10000"
          show-word-limit
          aria-label="案由"
          placeholder="例：房东不退我押金怎么办"
          @keydown.ctrl.enter="store.run()"
        />
        <div class="upload-row">
          <input
            ref="mainFileInput" type="file" accept=".pdf,.md,.txt,.text,.docx" class="file-input"
            @change="onPickFile($event, 'main')"
          />
          <button type="button" class="upload-btn" :disabled="!!parsing" @click="mainFileInput?.click()">
            {{ parsing === 'main' ? '读取中…' : '＋ 上传 PDF / Markdown 文件' }}
          </button>
          <span class="hint">{{ dragOver === 'main' ? '松开鼠标即可上传' : '可拖文件到这里，或点击上传；内容会加到上面的输入框' }}</span>
        </div>
      </div>
      <div class="controls">
        <el-select v-model="store.mode" class="sel-mode" aria-label="问题类型">
          <el-option label="自动判定" value="auto" />
          <el-option label="民事" value="civil" />
          <el-option label="刑事" value="criminal" />
          <el-option label="程序" value="procedure" />
        </el-select>
        <!-- placeholder 写「默认模型」而不是让它显示"请选择"：
             store.model 初值是空串，而 Element 把空串当"未选择"处理，
             所以不给 placeholder 的话会显示一个用户从没选过的"请选择"。 -->
        <el-select
          v-model="store.model"
          class="sel-model"
          placeholder="默认模型"
          aria-label="模型"
        >
          <el-option label="默认模型" value="" />
          <!--
            ★ 不可用的模型**显示成禁用**而不是从列表里消失 —— 见《方案》§9.10 第一条：
              "选它给出明确提示而非报错"。消失的话，用户会以为系统没有这个能力；
              灰着并写明原因，他才知道"要去找管理员配 key"。
            ★ 每一项都写明代价（免费/计费、快/慢、要不要排队），
              这是 §8.2③「用户知情才叫选择」——选之前就该知道自己在选什么。
          -->
          <el-option
            v-for="m in catalog?.models ?? []"
            :key="m.id"
            :label="optionLabel(m)"
            :value="m.id"
            :disabled="!m.available"
          >
            <span class="opt-tier">{{ m.tier }}</span>
            <span class="opt-main">{{ optionLabel(m) }}</span>
            <span v-if="!m.available" class="opt-off">不可用：{{ m.unavailable_reason }}</span>
            <span v-else-if="optionDetail(m)" class="opt-note">{{ optionDetail(m) }}</span>
          </el-option>
        </el-select>
        <el-button type="primary" :loading="store.running" @click="store.run()">
          {{ store.running ? `分析中 ${store.elapsedTick}s` : '开始分析' }}
        </el-button>
        <span class="hint">Ctrl + Enter 提交</span>
      </div>

      <!-- 用真正的 button 而不是给 el-tag 挂 @click：
           这样能被 Tab 到、能被 Enter 触发，鼠标悬停还能看到完整问题
           （原来截断成 14 个字且没有任何办法看到全文） -->
      <div class="examples">
        <span class="hint">试试：</span>
        <button
          v-for="q in examples"
          :key="q"
          type="button"
          class="ex"
          :title="q"
          @click="pick(q)"
        >
          {{ q.slice(0, 14) }}…
        </button>
        <button type="button" class="ex-refresh" title="换一批示例问题" @click="shuffleExamples">↻ 换一批</button>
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
    <!-- 拒答不是故障，是设计：所以它**不用告警色**（那会把它说成"出错了"），
         改用一条中性灰旁注 + 一把分数尺，让人看清"差多少、库里有什么" -->
    <el-card v-if="rej" shadow="never" class="card reject">
      <template #header>
        <div class="sec">
          <el-tag type="info" effect="plain">未覆盖</el-tag>
          <b>{{ rej.message }}</b>
        </div>
      </template>
      <el-descriptions :column="4" border size="small">
        <el-descriptions-item label="检索最高分">
          <span class="num">{{ rej.detail.top_score }}</span>
        </el-descriptions-item>
        <el-descriptions-item label="门槛">
          <span class="num">{{ rej.detail.threshold }}</span>
        </el-descriptions-item>
        <el-descriptions-item label="还差">
          <b class="gap num">{{ rej.detail.gap }}</b>
        </el-descriptions-item>
        <el-descriptions-item label="库里条文数">
          <span class="num">{{ rej.detail.norm_count }}</span>
        </el-descriptions-item>
      </el-descriptions>
      <ScoreRuler :score="rej.detail.top_score" :threshold="rej.detail.threshold" />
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
          <div class="sec">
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
          <el-descriptions-item label="耗时">
            <span class="num">{{ res.meta.elapsed_s }}</span> 秒
          </el-descriptions-item>
          <el-descriptions-item label="速度">
            <span class="num">{{ res.meta.tok_per_s ?? '—' }}</span> tok/s
          </el-descriptions-item>
          <el-descriptions-item label="把握">
            <!-- 把握度是一条单调的严重度梯度：只有**低**才配拿朱砂。
                 改版前是 高=绿 / 中=黄 / 低=蓝 —— 换个配色之后会变成
                 "低把握"是冷静的灰、而"中把握"是刺眼的红，恰好反了。 -->
            <el-tag
              size="small"
              :type="analysis.confidence === '高' ? 'success'
                : analysis.confidence === '中' ? 'info' : 'danger'"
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
          <!-- 导出按钮：**no-print**，否则它们会跟着报告一起被印进 PDF 里 -->
          <span class="export no-print">
            <el-button size="small" :disabled="!res.report_file" @click="downloadMarkdown">
              下载 Markdown
            </el-button>
            <el-button size="small" @click="savePdf">保存为 PDF</el-button>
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
          <div class="sec">
            <b>一、大前提：法条原文</b>
            <span class="hint">以下由系统从法条库检索并<b>原文引用，非模型生成</b></span>
          </div>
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
        <template #header>
          <div class="sec"><b>二、小前提：案件事实</b></div>
        </template>
        <el-table :data="analysis.facts" size="small" border>
          <el-table-column prop="id" label="编号" width="70" />
          <el-table-column prop="text" label="事实" />
          <el-table-column prop="aspect" label="类型" width="110" />
        </el-table>
      </el-card>

      <!-- 要件分析 -->
      <el-card v-if="analysis.elements.length" shadow="never" class="card">
        <template #header>
          <div class="sec">
            <b>三、要件分析</b>
            <!-- 说明里直接放上那两个印记：读表格之前先认识符号，一个来回就学会了 -->
            <span class="hint">
              要件出现
              <Mark shape="cross" tone="cinnabar" />
              <b>不成立</b> 才否定该罪/该请求；
              <Mark shape="ring" tone="muted" />
              <b>存疑</b> 属事实未明，不据此否定
            </span>
          </div>
        </template>
        <el-table :data="analysis.elements" size="small" border>
          <el-table-column prop="norm_id" label="法条" width="110" />
          <el-table-column prop="element" label="要件" width="110" />
          <el-table-column label="是否成立" width="106">
            <template #default="{ row }">
              <span class="met">
                <Mark
                  :shape="MET[row.met as Met]?.shape ?? 'ring'"
                  :tone="MET[row.met as Met]?.tone ?? 'muted'"
                />
                {{ MET[row.met as Met]?.text ?? row.met }}
              </span>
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
        <template #header>
          <div class="sec"><b>四、争议焦点</b></div>
        </template>
        <div v-for="(it, i) in analysis.issues" :key="i" class="issue">
          <p class="q">{{ i + 1 }}. {{ it.question }}</p>
          <p v-if="it.side_a" class="side"><b>控方/一方：</b>{{ it.side_a }}</p>
          <p v-if="it.side_b" class="side"><b>辩方/另一方：</b>{{ it.side_b }}</p>
        </div>
      </el-card>

      <!-- 结论 -->
      <el-card shadow="never" class="card">
        <template #header>
          <div class="sec"><b>五、结论</b></div>
        </template>
        <p v-if="analysis.conclusion" class="concl">{{ analysis.conclusion }}</p>
        <p v-else class="hint">系统未给出结论（闸门未通过）。</p>
        <p v-if="analysis.if_not" class="side">
          <b>条件分支：</b>{{ analysis.if_not }}
        </p>
      </el-card>

      <!-- 追问 -->
      <el-card v-if="analysis.need_to_ask?.length" shadow="never" class="card">
        <template #header>
          <div class="sec"><b>六、需要您补充的信息</b></div>
        </template>
        <ol class="asks">
          <li v-for="(q, i) in analysis.need_to_ask" :key="i">{{ q }}</li>
        </ol>
      </el-card>

      </template>
      <!-- 结构化视图结束 -->

      <!-- ───── 补充信息后重新分析 ─────
           放在两种视图之外：不管用户在看文书还是看结构化，都能找到它。
           报告本身已经列出了「需要您补充的信息」（need_to_ask），
           所以这里把那几条原样列出来当提醒，而不是让他回头去翻。 -->
      <el-card shadow="never" class="card no-print">
        <template #header>
          <div class="sec">
            <b>补充信息后重新分析</b>
            <span class="hint">
              事实越具体（时间、金额、有没有书面材料），分析越准。
            </span>
          </div>
        </template>

        <div v-if="analysis?.need_to_ask?.length" class="asks-ref">
          <span class="hint">报告说还缺这些：</span>
          <ul class="asks">
            <li v-for="(q, i) in analysis.need_to_ask" :key="i">{{ q }}</li>
          </ul>
        </div>

        <div
          class="drop-zone" :class="{ 'drag-over': dragOver === 'supplement' }"
          @dragenter="onDragEnter($event, 'supplement')"
          @dragover.prevent
          @dragleave="onDragLeave($event, 'supplement')"
          @drop="onDrop($event, 'supplement')"
        >
          <el-input
            v-model="supplement"
            type="textarea"
            :rows="3"
            maxlength="10000"
            show-word-limit
            aria-label="补充信息"
            placeholder="例：2026年3月1日签的合同，约定押一付三，微信转账记录还在，房东说墙面有损坏"
            @keydown.ctrl.enter="rerunWithSupplement"
          />
          <div class="upload-row">
            <input
              ref="suppFileInput" type="file" accept=".pdf,.md,.txt,.text,.docx" class="file-input"
              @change="onPickFile($event, 'supplement')"
            />
            <button type="button" class="upload-btn" :disabled="!!parsing" @click="suppFileInput?.click()">
              {{ parsing === 'supplement' ? '读取中…' : '＋ 上传 PDF / Markdown 文件' }}
            </button>
            <span class="hint">{{ dragOver === 'supplement' ? '松开鼠标即可上传' : '可拖文件到这里，或点击上传；内容加到补充框' }}</span>
          </div>
        </div>
        <div class="controls">
          <el-button
            type="primary"
            :loading="store.running"
            :disabled="!supplement.trim()"
            @click="rerunWithSupplement"
          >
            补充后重新分析
          </el-button>
          <span class="hint">Ctrl + Enter 提交</span>
        </div>
      </el-card>
    </template>
  </div>
</template>

<style scoped>
/*
 * 本页只写"这一页特有"的样式。.page / .card / .hint / .num / .sec / .pager
 * 都在 style.css 里统一定义（改版前每个页面各复制一份，数值还互不相同）。
 */
.field-head {
  display: flex;
  align-items: baseline;
  gap: var(--sp-3);
  flex-wrap: wrap;
  margin-bottom: var(--sp-2);
}
.field-label {
  font-size: var(--fs-md);
  font-weight: 600;
  letter-spacing: 0.06em;
}
.controls {
  display: flex;
  align-items: center;
  gap: var(--sp-2);
  margin-top: var(--sp-3);
  flex-wrap: wrap;
}
.sel-mode {
  width: 132px;
}
.sel-model {
  width: 190px;
}
/* 导出按钮推到 viewbar 右端 */
.export {
  margin-left: auto;
  display: inline-flex;
  gap: var(--sp-1);
}
/* 补充信息卡里，把报告说"还缺什么"原样列出来当提醒 */
.asks-ref {
  margin-bottom: var(--sp-3);
}
.asks-ref .asks {
  margin: var(--sp-1) 0 0;
  padding-left: 20px;
  font-size: var(--fs-sm);
  line-height: 1.8;
  color: var(--ink-2);
}
/* 下拉里每行的第二段说明。主文案给"选什么"，说明给"代价是什么" ——
   两者都必须在，只有主文案的话用户不知道选它意味着什么。 */
.opt-main {
  margin-right: var(--sp-2);
}
/* 档次标签：下拉里**第一个**看到的东西 —— 用户是按档次选的。
   用淡墨底 + 等宽感，跟模型名区分开，但**不用任何功能色**：
   档次高低不是"好坏"，也不是告警。 */
.opt-tier {
  display: inline-block;
  min-width: 5.5em;
  margin-right: var(--sp-2);
  padding: 0 6px;
  border-radius: var(--r-1);
  background: var(--wash);
  color: var(--ink-2);
  font-size: var(--fs-xs);
  text-align: center;
}
.opt-note {
  /* 「什么时候用 + 实测数字」那一段会长（"默认本地档：… ｜ 实测 47s/条 · 闸门 20/28"），
     跟主文案挤在一行会把下拉撑得很难看 —— 让它另起一行。 */
  display: block;
  font-size: var(--fs-xs);
  color: var(--ink-3);
}
/* 不可用：**不用告警色**。这不是错误，是"这个部署没配"，
   而告警色在这个界面里是留给"这条别信"的。 */
.opt-off {
  font-size: var(--fs-xs);
  color: var(--ink-4);
}
.examples {
  margin-top: var(--sp-3);
  display: flex;
  align-items: center;
  gap: var(--sp-1);
  flex-wrap: wrap;
}
/* 真实的按钮元素，但长成卷宗索引条的样子 */
.ex {
  font: inherit;
  font-size: var(--fs-xs);
  color: var(--ink-2);
  background: var(--surface);
  border: 1px solid var(--rule);
  border-radius: var(--r-1);
  padding: 1px 6px;
  cursor: pointer;
  transition:
    border-color var(--el-transition-duration) ease,
    color var(--el-transition-duration) ease;
}
.ex:hover {
  color: var(--ink);
  border-color: var(--rule-strong);
  background: var(--wash);
}
/* 换一批：虚线边、淡墨色，与示例问题（实线）区分开 */
.ex-refresh {
  font: inherit;
  font-size: var(--fs-xs);
  color: var(--ink-3);
  background: transparent;
  border: 1px dashed var(--rule-strong);
  border-radius: var(--r-1);
  padding: 1px 8px;
  cursor: pointer;
  white-space: nowrap;
}
.ex-refresh:hover {
  color: var(--ink);
  border-color: var(--ink-3);
  background: var(--wash);
}
/* 闸门标签推到卡片头的右端 */
.right {
  margin-left: auto;
}
/* 拒答卡：中性灰旁注标记它是"另一类结果"，不是"出错了" */
.reject {
  border-left: 2px solid var(--rule-strong);
}
.gap {
  color: var(--cinnabar);
}
.err {
  white-space: pre-wrap;
  font-size: var(--fs-xs);
  margin: var(--sp-1) 0 0;
}
.err-code {
  margin-left: var(--sp-2);
  font-family: var(--font-mono);
}
.mt {
  margin-top: var(--sp-3);
}
.viewbar {
  margin-top: var(--sp-3);
  display: flex;
  align-items: center;
  gap: var(--sp-3);
  flex-wrap: wrap;
}
.viol {
  margin: var(--sp-1) 0 0;
  padding-left: 18px;
  font-size: var(--fs-xs);
}
.charge {
  margin: var(--sp-3) 0 0;
}
.issue {
  padding: var(--sp-2) 0;
  border-bottom: 1px solid var(--rule);
}
.issue:last-child {
  border-bottom: none;
}
.q {
  margin: 0 0 var(--sp-1);
  font-weight: 600;
}
.side {
  margin: 2px 0;
  font-size: var(--fs-sm);
  color: var(--ink-2);
}
.concl {
  font-size: var(--fs-md);
  font-weight: 600;
  line-height: var(--lh-base);
  margin: 0;
}
.asks {
  margin: 0;
  padding-left: 20px;
  line-height: 2;
}
/* 要件三态：印记 + 文字标签。文字必须有 —— 印记负责形状区分，
   文字负责无歧义，两者缺一不可 */
.met {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  white-space: nowrap;
}
/* 文件上传：隐藏原生 input，用虚线按钮触发，与「换一批」的虚线风格一致 */
.drop-zone { border-radius: var(--r-2); transition: background .15s; }
.drop-zone.drag-over { background: var(--wash); }
.upload-row {
  display: flex; flex-direction: column; align-items: center; justify-content: center;
  gap: var(--sp-2); margin-top: var(--sp-3);
  min-height: 96px; padding: var(--sp-3);
  border: 1px dashed var(--rule-strong); border-radius: var(--r-2);
  text-align: center; transition: background .15s, border-color .15s;
}
.drop-zone.drag-over .upload-row { border-color: var(--ink); background: var(--wash); }
.file-input { display: none; }
.upload-btn {
  font: inherit; font-size: var(--fs-xs); line-height: 22px; padding: 2px 10px;
  cursor: pointer; background: transparent; color: var(--ink-2);
  border: 1px dashed var(--rule-strong); border-radius: var(--r-2);
}
.upload-btn:hover:not(:disabled) { border-color: var(--ink); color: var(--ink); background: var(--wash); }
.upload-btn:disabled { opacity: .5; cursor: not-allowed; }
</style>
