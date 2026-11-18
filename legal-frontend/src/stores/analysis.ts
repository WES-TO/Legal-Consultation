import { defineStore } from 'pinia'
import { ref } from 'vue'

import { streamAnalyse } from '@/api/sse'
import type { AnalyseResult, ModeKey, NotCoveredPayload, StageEvent } from '@/api/types'

/** 阶段时间线的每一格。state: pending 未开始 / active 进行中 / done 完成 / fail 出错 */
export type StageState = 'pending' | 'active' | 'done' | 'fail'

export interface Stage {
  key: string
  label: string
  state: StageState
  /** 副标题：检索条数、耗时之类的具体信息 */
  detail?: string
  at?: number
}

function freshStages(): Stage[] {
  return [
    // ★ 排队格放**最前面**。放后面的话时间线会出现"模型分析已完成 → 排队等待中"
    //   这种倒着的顺序。而它排在最前面之所以不用改任何推进逻辑，是因为
    //   markBefore() 会把目标格之前的全部标成完成 —— 没有排队时这一格
    //   自然被 `markBefore('retrieved')` 顺手带过，一次都不会显示成 pending。
    //
    //   ⚠️ 排队格必须有，不能"没排队就不占位置"：等待期间它是唯一在动的东西，
    //      正是它把"点了没反应"变成"前面还有 N 人，约 X 秒"。
    { key: 'queued', label: '排队等待', state: 'pending' },
    { key: 'mode', label: '识别问题类型', state: 'pending' },
    { key: 'retrieved', label: '检索法条库', state: 'pending' },
    { key: 'generating', label: '模型分析', state: 'pending' },
    { key: 'verifying', label: '校验闸门', state: 'pending' },
  ]
}

export const useAnalysisStore = defineStore('analysis', () => {
  const query = ref('')
  const mode = ref<'auto' | ModeKey>('auto')
  const model = ref<string>('') // 空 = 用后端默认
  const running = ref(false)
  const stages = ref<Stage[]>(freshStages())
  const elapsed = ref(0)

  const result = ref<AnalyseResult | null>(null)
  const rejected = ref<NotCoveredPayload | null>(null)
  const error = ref<string | null>(null)
  /** 本次用的相关性门槛，来自后端的 retrieved/rejected 事件。
   *  ★ 必须从后端拿，**不能在前端按模式写死** —— 原先 ConsultView 里写的是
   *  `criminal ? 14 : civil ? 27`，而刑事门槛早就是 26.5 了（14 是 2026-09-23
   *  那次标定前的值），于是刻度尺上的线一直画在错的位置上，还看不见。
   *  门槛是**按语料标定**的，前端唯一能做的就是不复制这个数字。 */
  const threshold = ref<number | null>(null)
  /** 错误码，来自网关/Python 的 `error` 字段（如 ANALYSIS_SERVICE_DOWN）。
   *  只留 message 的话，UI 分不清"分析服务没启动"和"网络抖动" —— 两者的
   *  处置完全不同（前者要去启 Python，后者重试就行）。 */
  const errorCode = ref<string | null>(null)

  let timer: number | undefined

  /** 已用秒数 —— 模型那一格要跑几十秒，没有计时器用户会以为卡死了 */
  const elapsedTick = ref(0)

  function setStage(key: string, state: StageState, detail?: string) {
    const s = stages.value.find((x) => x.key === key)
    if (!s) return
    s.state = state
    if (detail !== undefined) s.detail = detail
    s.at = Date.now()
  }

  function markBefore(key: string) {
    // 走到某一格时，把它前面的都标成完成（防止因事件丢失而卡在 active）
    const idx = stages.value.findIndex((x) => x.key === key)
    stages.value.slice(0, idx).forEach((s) => {
      if (s.state !== 'done') s.state = 'done'
    })
  }

  function reset() {
    stages.value = freshStages()
    result.value = null
    rejected.value = null
    error.value = null
    errorCode.value = null
    threshold.value = null
    elapsedTick.value = 0
  }

  /**
   * 彻底清空 —— 退出登录 / 换账号时调用。
   * ★ 与 reset() 的区别：reset() 只清"上一次分析的结果"，保留用户输入框里的问题
   *   （用户点"重新分析"时不想重打字）；clearAll() 连 query / mode / model 一起清。
   *   不这么做的话，上一个用户没手动清空的问题会留在内存 store 里 ——
   *   同一个浏览器不刷新就换账号登录，下一个人直接看到别人的案情与结论。
   */
  function clearAll() {
    window.clearInterval(timer)
    running.value = false
    query.value = ''
    mode.value = 'auto'
    model.value = ''
    elapsed.value = 0
    reset()
  }

  async function run() {
    const q = query.value.trim()
    if (!q || running.value) return

    reset()
    running.value = true
    const t0 = Date.now()
    window.clearInterval(timer)
    timer = window.setInterval(() => {
      elapsedTick.value = Math.round((Date.now() - t0) / 1000)
    }, 200)

    try {
      await streamAnalyse(
        { query: q, mode: mode.value, model: model.value || null },
        (e: StageEvent) => {
          switch (e.event) {
            case 'queued':
              // 排队格是**唯一**在等待期间会动的格子，所以它必须显示具体数字：
              // 「前面 3 人 · 约 120 秒」比「排队中」有用的多 —— 后者和卡死长得一样。
              setStage(
                'queued',
                'active',
                `前面 ${e.data.ahead} 人 · 约 ${e.data.eta_s} 秒` +
                  `（单次约 ${e.data.per_request_s}s）`,
              )
              break
            case 'mode':
              // 轮到了 —— 把排队格收掉。**不能省**：没有排队时后端不发 queued 事件，
              // 这一格还是 pending，markBefore('retrieved') 才会带过它，
              // 而 mode 与 retrieved 之间隔着一次检索；显式收掉它，
              // 时间线上就不会出现"识别问题类型 ✓ 但排队等待还在转"的错位。
              markBefore('mode')
              setStage('mode', 'done', e.data.reason)
              break
            case 'retrieved':
              markBefore('retrieved')
              threshold.value = e.data.threshold
              setStage('retrieved', 'done', `命中 ${e.data.count} 条`)
              break
            case 'rejected':
              rejected.value = e.data
              // 被拒时也要记门槛 —— 刻度尺正是在"为什么被拒"这个场景下最有用
              threshold.value = e.data.detail.threshold
              markBefore('retrieved')
              setStage('retrieved', 'done', `未过门槛（差 ${e.data.detail.gap} 分）`)
              break
            case 'generating':
              markBefore('generating')
              setStage('generating', 'active', e.data.model)
              break
            case 'verifying':
              markBefore('verifying')
              setStage('generating', 'done')
              setStage('verifying', 'active')
              break
            case 'done':
              setStage('generating', 'done')
              setStage('verifying', e.data.verdict.passed ? 'done' : 'fail',
                       e.data.verdict.passed ? '通过' : '有告警')
              result.value = e.data
              break
            case 'error':
              stages.value.forEach((s) => {
                if (s.state === 'active') s.state = 'fail'
              })
              errorCode.value = e.data.error ?? null
              error.value = e.data.message
              break
          }
        },
      )
    } catch (e) {
      stages.value.forEach((s) => {
        if (s.state === 'active' || s.state === 'pending') s.state = 'fail'
      })
      // 流根本没建起来（网关都没通）—— 这时没有 event:error 可读，只能归类为网络层
      errorCode.value = 'STREAM_FAILED'
      error.value = e instanceof Error ? e.message : String(e)
    } finally {
      window.clearInterval(timer)
      elapsed.value = Math.round((Date.now() - t0) / 1000)
      running.value = false
    }
  }

  return {
    query, mode, model, running, stages, elapsed, elapsedTick,
    result, rejected, error, errorCode, threshold,
    run, reset, clearAll,
  }
})
