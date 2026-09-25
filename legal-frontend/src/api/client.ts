import type {
  AnalyseResult,
  ApiErrorPayload,
  Norm,
  NotCoveredPayload,
  ProbeResult,
  ReportDetail,
  ReportListResult,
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
    /** 以下仅在 Python 不可用时存在 */
    error?: string
    host?: string
    hint?: string
  }
}

async function post<T>(path: string, body: unknown): Promise<T> {
  const res = await fetch(path, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  })

  if (res.status === 422) {
    const p = (await res.json()) as NotCoveredPayload
    throw new NotCoveredError(p)
  }
  if (!res.ok) {
    let msg = `HTTP ${res.status}`
    try {
      msg = ((await res.json()) as ApiErrorPayload).message ?? msg
    } catch {
      /* 响应体不是 JSON，就用状态码 */
    }
    throw new Error(msg)
  }
  return (await res.json()) as T
}

/** GET 版：错误处理和 post 保持一致 —— 非 2xx 一律把后端的 {message} 抛出来 */
async function get<T>(path: string): Promise<T> {
  const res = await fetch(path)
  if (!res.ok) {
    let msg = `HTTP ${res.status}`
    try {
      msg = ((await res.json()) as ApiErrorPayload).message ?? msg
    } catch {
      /* 响应体不是 JSON，就用状态码 */
    }
    throw new Error(msg)
  }
  return (await res.json()) as T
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
