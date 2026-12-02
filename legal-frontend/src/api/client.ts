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
  ReportMetaPatch,
  WhoAmI,
  LoginResult,
  AdminUser,
  AdminStats,
  AdminReport,
  AdminAuditItem,
  AdminNorm,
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

async function patchApi<T>(path: string, body: unknown): Promise<T> {
  const res = await fetch(path, {
    method: 'PATCH',
    headers: { 'Content-Type': 'application/json', ...authHeaders() },
    body: JSON.stringify(body),
  })
  if (!res.ok) return fail(res)
  return (await res.json()) as T
}

async function del<T>(path: string): Promise<T> {
  const res = await fetch(path, { method: 'DELETE', headers: authHeaders() })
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

/**
 * 用户名密码登录拿 token。
 * ★ 不走 fail()：登录失败的 401 是业务结果，不该触发 onUnauthorized（在登录页自我跳转）。
 */
export async function login(
  username: string, password: string,
): Promise<{ ok: boolean; data?: LoginResult; message?: string }> {
  let res: Response
  try {
    res = await fetch('/api/v1/auth/login', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ username, password }),
    })
  } catch {
    return { ok: false, message: '连不上网关，请确认服务已启动' }
  }
  if (res.ok) return { ok: true, data: (await res.json()) as LoginResult }
  let message = `HTTP ${res.status}`
  try {
    message = ((await res.json()) as ApiErrorPayload).message ?? message
  } catch { /* 响应体不是 JSON */ }
  return { ok: false, message }
}

/** 探测评委演示入口是否开启（未登录时可调） */
export async function demoAvailable(): Promise<boolean> {
  try {
    const res = await fetch('/api/v1/auth/demo-enabled')
    if (!res.ok) return false
    return ((await res.json()) as { enabled: boolean }).enabled === true
  } catch {
    return false
  }
}

/**
 * 评委演示入口：按角色直接换 token（需后端 demo-enabled=true）。
 * 与 login 一样不走 fail()，避免业务 404/401 触发跳登录页。
 */
export async function demoLogin(
  role: 'admin' | 'user',
  key: string,
): Promise<{ ok: boolean; data?: LoginResult; message?: string }> {
  let res: Response
  try {
    res = await fetch('/api/v1/auth/demo', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ role, password: key }),
    })
  } catch {
    return { ok: false, message: '连不上网关' }
  }
  if (res.ok) return { ok: true, data: (await res.json()) as LoginResult }
  let message = `HTTP ${res.status}`
  try { message = ((await res.json()) as ApiErrorPayload).message ?? message } catch { /* 非 JSON */ }
  return { ok: false, message }
}

/** 退出登录：让服务端 token 失效（失败也要清本地） */
export async function logout(): Promise<void> {
  try {
    await fetch('/api/v1/auth/logout', { method: 'POST', headers: authHeaders() })
  } catch { /* 网络失败也要继续清本地 */ }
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

// ---- 历史报告元数据（正文不动）----
export function updateReportMeta(name: string, meta: ReportMetaPatch): Promise<NonNullable<ReportDetail['meta']>> {
  return patchApi<NonNullable<ReportDetail['meta']>>(
    `/api/v1/reports/${encodeURIComponent(name)}/meta`, meta)
}
export function deleteReport(name: string): Promise<{ name: string; deleted: boolean }> {
  return del(`/api/v1/reports/${encodeURIComponent(name)}`)
}
export function restoreReport(name: string): Promise<{ name: string; deleted: boolean }> {
  return post(`/api/v1/reports/${encodeURIComponent(name)}/restore`, {})
}

// ---- 管理端七板块 ----
export function adminStats(): Promise<AdminStats> {
  return get<AdminStats>('/api/v1/admin/stats')
}
export function adminListUsers(): Promise<{ items: AdminUser[]; total: number }> {
  return get('/api/v1/admin/users')
}
export function adminCreateUser(data: { username: string; password: string; role: string; displayName?: string }): Promise<{ username: string; role: string }> {
  return post('/api/v1/admin/users', data)
}
export function adminUpdateUser(username: string, patch: { password?: string; role?: string; displayName?: string; enabled?: boolean }): Promise<{ username: string; updated: boolean }> {
  return patchApi(`/api/v1/admin/users/${encodeURIComponent(username)}`, patch)
}
export function adminDeleteUser(username: string): Promise<{ username: string; deleted: boolean }> {
  return del(`/api/v1/admin/users/${encodeURIComponent(username)}`)
}
export function adminReports(): Promise<{ items: AdminReport[]; total: number }> {
  return get('/api/v1/admin/reports')
}
export function adminSetOwner(name: string, owner: string): Promise<{ name: string; owner: string }> {
  return patchApi(`/api/v1/admin/reports/${encodeURIComponent(name)}/owner`, { owner })
}
export function adminDeleteReport(name: string): Promise<{ name: string; deleted: boolean }> {
  return del(`/api/v1/admin/reports/${encodeURIComponent(name)}`)
}
export function adminRestoreReport(name: string): Promise<{ name: string; deleted: boolean }> {
  return post(`/api/v1/admin/reports/${encodeURIComponent(name)}/restore`, {})
}
export function adminAudit(): Promise<{ items: AdminAuditItem[]; total: number }> {
  return get('/api/v1/admin/audit')
}
export function adminModels(): Promise<ModelsResult> {
  return get<ModelsResult>('/api/v1/admin/models')
}
export function adminHealth(): Promise<Record<string, unknown>> {
  return get<Record<string, unknown>>('/api/v1/admin/health')
}
export function adminNorms(mode: string, q: string): Promise<{ items: AdminNorm[]; total: number; normFile: string }> {
  const p = new URLSearchParams({ mode, q })
  return get(`/api/v1/admin/norms?${p.toString()}`)
}

/** 文档解析：把文件读成 base64 交给后端，返回清洗后的正文 */
export interface ExtractResult {
  text: string
  source: string
  fmt: string
  pages: number | null
  truncated: boolean
  max_chars: number
}
export async function extractDocument(file: File): Promise<ExtractResult> {
  const ext = file.name.slice(file.name.lastIndexOf('.')).toLowerCase()
  if (!['.pdf', '.md', '.txt', '.text', '.docx'].includes(ext)) {
    throw new Error('只支持 PDF、Markdown、txt 或 Word 文档')
  }
  const buf = await file.arrayBuffer()
  // 分块转 base64，避免大文件一次 String.fromCharCode 参数过多爆栈
  const bytes = new Uint8Array(buf)
  let binary = ''
  const CHUNK = 0x8000
  for (let i = 0; i < bytes.length; i += CHUNK) {
    binary += String.fromCharCode(...bytes.subarray(i, i + CHUNK))
  }
  return post('/api/v1/extract', {
    filename: file.name,
    content_b64: btoa(binary),
  })
}

// ---- 收藏（用户端）----
export interface FavoriteItem {
  name: string
  query?: string | null
  ts?: string | null
  mode?: string | null
  owner?: string
  deleted?: boolean
}
export function addFavorite(reportName: string): Promise<{ reportName: string; favorited: boolean }> {
  return post('/api/v1/favorites', { reportName })
}
export function removeFavorite(name: string): Promise<{ reportName: string; favorited: boolean }> {
  return del(`/api/v1/favorites/${encodeURIComponent(name)}`)
}
export function listFavorites(): Promise<{ items: FavoriteItem[]; total: number }> {
  return get('/api/v1/favorites')
}
export function checkFavorite(name: string): Promise<{ favorited: boolean }> {
  return get(`/api/v1/favorites/check/${encodeURIComponent(name)}`)
}

// ---- 反馈（用户端）----
export interface FeedbackItem {
  id: number
  username: string
  content: string
  status: string
  reply: string
  created_at: string
  updated_at: string
}
export function submitFeedback(content: string): Promise<{ id: number; submitted: boolean }> {
  return post('/api/v1/feedback', { content })
}
export function listMyFeedback(): Promise<{ items: FeedbackItem[] }> {
  return get('/api/v1/feedback')
}

// ---- 管理端收藏 / 反馈 ----
export interface AdminFavoriteItem {
  username: string
  report_name: string
  report_owner?: string
  created_at: string
}
export function adminFavorites(): Promise<{ items: AdminFavoriteItem[]; total: number }> {
  return get('/api/v1/admin/favorites')
}
export function adminFeedback(): Promise<{ items: FeedbackItem[]; total: number }> {
  return get('/api/v1/admin/feedback')
}
export function adminHandleFeedback(id: number, status: string, reply: string): Promise<{ id: number; status: string; reply: string }> {
  return patchApi(`/api/v1/admin/feedback/${id}`, { status, reply })
}

// ---- 法律智能体（侧边抽屉）----
export interface AgentMessage {
  id: number
  role: 'user' | 'assistant'
  content: string
  created_at: string
}
export interface AgentState {
  configured: boolean
  dailyLimit: number
  used: number
  remaining: number | null
  messages: AgentMessage[]
}
export function agentState(): Promise<AgentState> {
  return get('/api/v1/agent/state')
}
export function agentChat(message: string): Promise<{ reply: string; used: number; dailyLimit: number; remaining: number | null }> {
  return post('/api/v1/agent/chat', { message })
}
export function agentClear(): Promise<{ cleared: boolean }> {
  return del('/api/v1/agent/history')
}
/** 删除自己的单条对话（后端会连带删掉该轮回答） */
export function agentDeleteOne(id: number): Promise<{ id: number; deleted: number }> {
  return del(`/api/v1/agent/history/${id}`)
}

// ---- 管理端：法宝治理 ----
export interface AdminChatItem {
  id: number
  username: string
  role: 'user' | 'assistant'
  content: string
  /** 用户是否已删除（软删除）。管理端仍可见，界面划线标注。 */
  deleted: number | boolean
  created_at: string
}
export interface AdminAgentData {
  items: AdminChatItem[]
  total: number
  quotaToday: Array<{ username: string; used: number }>
  filter: string
}
export function adminAgentChats(username?: string, limit?: number): Promise<AdminAgentData> {
  const p = new URLSearchParams()
  if (username) p.set('username', username)
  if (limit) p.set('limit', String(limit))
  const qs = p.toString()
  return get(`/api/v1/admin/agent/chats${qs ? `?${qs}` : ''}`)
}
export function adminDeleteAgentChat(id: number): Promise<{ id: number; deleted: boolean }> {
  return del(`/api/v1/admin/agent/chats/${id}`)
}
export function adminClearAgentChats(username: string): Promise<{ username: string; deleted: number }> {
  return del(`/api/v1/admin/agent/chats?username=${encodeURIComponent(username)}`)
}
export function adminResetAgentQuota(username: string): Promise<{ username: string; used: number }> {
  return post(`/api/v1/admin/agent/quota/${encodeURIComponent(username)}/reset`, {})
}
