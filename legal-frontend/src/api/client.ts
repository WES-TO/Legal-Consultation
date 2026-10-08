import { authHeaders, onUnauthorized } from './auth'
import type {
  AnalyseResult,
  ApiErrorPayload,
  Norm,
  ModelsResult,
  NotCoveredPayload,
  ProbeResult,
  ReportDetail,
  ReportListResult,
  WhoAmI,
} from './types'

/** 后端返回的 422 是「库未覆盖」—— 那是设计如此，不是故障 */
export class NotCoveredError extends Error {
  payload: NotCoveredPayload
  constructor(p: NotCoveredPayload) {
    super(p.message)
    this.name = 'NotCoveredError'
    this.payload = p
  }
}

export interface OllamaHealth {
  ok: boolean
  host: string
  models: string[]
  error: string
}

/**
 * `GET /api/v1/health` 的响应。
 *
 * ⚠️ 是**两层嵌套**的：网关自己的状态在 `gateway`，Python 分析服务的在 `analysis`。
 * 这里原先被写成了**平的**（`ok` / `ollama` / `norms` / `model` 都在顶层），
 * 与实际契约不符 —— 于是 `/system` 页读 `h.ollama.ok` 读到的是 `undefined`，
 * `h.ollama.ok` 直接抛错，整页白屏。TS 不会救你：接口只是类型断言，
 * 运行时不做校验，`vue-tsc` 照样通过。
 *
 * ⚠️ `analysis` 里那些字段**只在 Python 活着时才有**。Python 挂掉时后端返回的是
 * `{ok:false, error, host, hint}`（见 HealthController），所以它们必须是可选的，
 * 页面也得先判 `analysis.ok` 再读。
 */
export interface HealthResult {
  /** 总开关：analysis.ok */
  ok: boolean
  gateway: { service: string; port: number; ok: boolean }
  analysis: {
    ok: boolean
    /** 以下仅在 Python 存活时存在 */
    ollama?: OllamaHealth
    norms?: Record<string, { count: number; threshold: number }>
    model?: string
    num_predict?: number
    /**
     * 推理队列的状态。**只在一台机器上串行推理**（780M 核显 + `OLLAMA_NUM_PARALLEL=1`），
     * 这一项回答的是"点了没反应到底是没点成功，还是前面有人"。
     */
    queue?: {
      running: boolean
      waiting: number
      per_request_s: number
      eta_s: number
    }
    /**
     * 今天的云端额度。**要让用户看得到** —— "问了几次就被拒"如果只体现为一个
     * 429，体验上等于系统坏了（他会反复重试，而重试不会让额度回来）。
     * `remaining` 为 null = 不限。
     */
    quota?: { limit: number; used: number; remaining: number | null }
    /** 以下仅在 Python 不可用时存在 */
    error?: string
    host?: string
    hint?: string
  }
}

/**
 * 非 2xx 的统一出口。**401 走这里也走不掉** —— 见 `onUnauthorized()`：
 * 那一步负责清口令 + 弹解锁框，抛出去的 message 只是给页面显示用。
 */
async function fail(res: Response): Promise<never> {
  if (res.status === 401) {
    onUnauthorized()
  }
  let msg = `HTTP ${res.status}`
  try {
    msg = ((await res.json()) as ApiErrorPayload).message ?? msg
  } catch {
    /* 响应体不是 JSON，就用状态码 */
  }
  throw new Error(msg)
}

async function post<T>(path: string, body: unknown): Promise<T> {
  const res = await fetch(path, {
    method: 'POST',
    // ★ 口令头在这里加，**不要**让每个调用方自己记得 —— 全前端只有 post/get
    //   和 sse.ts 的流式请求这三处 fetch，口令只有加在这三处才不会有漏网的。
    headers: { 'Content-Type': 'application/json', ...authHeaders() },
    body: JSON.stringify(body),
  })

  if (res.status === 422) {
    const p = (await res.json()) as NotCoveredPayload
    throw new NotCoveredError(p)
  }
  if (!res.ok) return fail(res)
  return (await res.json()) as T
}

/** GET 版：错误处理和 post 保持一致 —— 非 2xx 一律把后端的 {message} 抛出来 */
async function get<T>(path: string): Promise<T> {
  const res = await fetch(path, { headers: authHeaders() })
  if (!res.ok) return fail(res)
  return (await res.json()) as T
}

/**
 * 当前身份。**它本身就是一个"这个口令对不对"的探针**（网关侧刻意没把它加进白名单）。
 *
 * 三处用途：启动时判断要不要弹解锁框、录入后立刻验证口令、界面上显示"当前是谁"。
 * 闸门关着时返回 `{user: "", authenticated: false}` —— 前端据此知道
 * **不需要登录**，而不是"口令错了"。
 */
export function whoami(): Promise<WhoAmI> {
  return get<WhoAmI>('/api/v1/auth/whoami')
}

export function getHealth(): Promise<HealthResult> {
  return get<HealthResult>('/api/v1/health')
}

/** 历史报告列表（新 → 旧）。q 对咨询内容做子串过滤 */
export function listReports(
  opts: { limit?: number; offset?: number; q?: string } = {},
): Promise<ReportListResult> {
  const p = new URLSearchParams()
  if (opts.limit != null) p.set('limit', String(opts.limit))
  if (opts.offset != null) p.set('offset', String(opts.offset))
  if (opts.q) p.set('q', opts.q)
  return get<ReportListResult>(`/api/v1/reports?${p.toString()}`)
}

/** 取一份历史报告的正文。name 是落盘文件名，由列表接口给出 */
export function getReport(name: string): Promise<ReportDetail> {
  return get<ReportDetail>(`/api/v1/reports/${encodeURIComponent(name)}`)
}

/**
 * 可用模型清单 —— 模型下拉的**唯一**数据源。
 *
 * ★ 为什么要有这个接口：下拉原来是硬编码两项，而"有哪些模型可用"是一台机器
 * （本机装了哪个 7b）加一份配置（服务端有没有云 key）的函数。硬编码必然漂移，
 * 而漂移的表现是"选了一个跑不了的模型"——用户只会觉得"点了没反应"。
 */
export function listModels(): Promise<ModelsResult> {
  return get<ModelsResult>('/api/v1/models')
}

/** 法条库探针 —— **不调模型**，秒回。扩库和调门槛时的主力工具 */
export function probe(query: string, mode = 'auto'): Promise<ProbeResult> {
  return post<ProbeResult>('/api/v1/search', { query, mode })
}

export interface NormListResult {
  mode: string
  total: number
  offset: number
  limit: number
  norm_file: string
  items: Norm[]
}

/**
 * 法条库浏览 —— **只读列表，不是检索**。
 *
 * ⚠️ 它做的是"按键**字面**筛选"（后端 `NormsController` 直接读文件，搜的是
 * 条号 + 正文 + 法规名 + 罪名 + tags 里的子串），而真正的检索
 * （BM25 + 同义词扩展 + 四层加权 + 门槛判定）在 Python 侧的
 * `probe()` / `POST /api/v1/search`。两者结果会**明显不同**：
 * 这里搜「彩礼」一条都匹配不到（民法典里用的是"婚前财产"），
 * 而检索能靠同义词召回到第 1063 条。
 * 页面上必须把这一点说清楚，否则用户会以为"库里没有"。
 */
export function listNorms(
  opts: { mode?: string; q?: string; limit?: number; offset?: number } = {},
): Promise<NormListResult> {
  const p = new URLSearchParams()
  p.set('mode', opts.mode ?? 'civil')
  if (opts.q) p.set('q', opts.q)
  if (opts.limit != null) p.set('limit', String(opts.limit))
  if (opts.offset != null) p.set('offset', String(opts.offset))
  return get<NormListResult>(`/api/v1/norms?${p.toString()}`)
}

/** 同步分析（给脚本用）。前端请走 SSE 版，否则几十秒里界面没有任何反馈 */
export function analyseSync(
  query: string,
  mode = 'auto',
  model?: string | null,
): Promise<AnalyseResult> {
  return post<AnalyseResult>('/api/v1/analyse', {
    query,
    mode,
    model: model || null,
    save_report: true,
  })
}
