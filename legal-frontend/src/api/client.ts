import type {
  AnalyseResult,
  ApiErrorPayload,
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

export interface HealthResult {
  ok: boolean
  ollama: { ok: boolean; host: string; models: string[]; error: string }
  norms: Record<string, { count: number; threshold: number }>
  model: string
  num_predict: number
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
  return fetch('/api/v1/health').then((r) => r.json())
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
