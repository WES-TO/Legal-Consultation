/**
 * API 契约的可执行版本。
 *
 * 这些类型和 `B:\demo\Legal Consultation\api.py` 一一对应。
 * 字段写错编译期就报，比对着文档看可靠 —— 后端改了接口，这里会立刻红。
 */

export type ModeKey = 'civil' | 'criminal' | 'procedure'
export type RequestedMode = 'auto' | ModeKey

/** 要件三态。unclear = 用户没说、无从判断（不是"不成立"） */
export type Met = 'yes' | 'no' | 'unclear'

export interface Norm {
  id: string
  law: string
  short: string
  no: string
  text: string
  num: number | null
  hierarchy: string
  status: string
  tags: string[]
  effective_from: string | null
  source: string | null
  /** 刑事条文自带罪名，如「交通肇事罪」；民事为 null */
  charge: string | null
  /** 关联条文 id（如交通肇事罪 → 道交法「道路」定义） */
  related?: string[]
  /** 检索分数，retrieved[] / cited[] / candidates[] 里才有 */
  score?: number
  /** 探针接口专用：这条是否过了门槛 */
  over_threshold?: boolean
}

export interface Fact {
  id: string
  text: string
  aspect: string
}

export interface Element {
  norm_id: string
  element: string
  met: Met
  why: string
  facts?: string[]
}

export interface Issue {
  question: string
  side_a?: string
  side_b?: string
}

export interface PossibleCharge {
  charge: string
  norm_id?: string
  reason: string
}

export interface Sentencing {
  factor: string
  direction: string
  basis?: string
}

export interface Analysis {
  facts: Fact[]
  cited_ids: string[]
  elements: Element[]
  issues: Issue[]
  conclusion: string
  if_not?: string
  need_to_ask: string[]
  confidence: '高' | '中' | '低'
  // ---- 刑事特有 ----
  /** 由要件表**推导**得出，不是模型填的 */
  charge?: string
  possible_charges?: PossibleCharge[]
  sentencing?: Sentencing[]
}

export interface Verdict {
  passed: boolean
  violations: string[]
  summary: string
}

export interface Contradiction {
  kind: string
  detail: string
  severity: number
  source: string
  must_disclose: boolean
}

export interface RuleResult {
  contradictions: Contradiction[]
  to_prove: string[]
  unilateral: string[]
}

export interface RunMeta {
  elapsed_s: number
  eval_count: number
  prompt_eval_count: number
  tok_per_s: number | null
  model: string
  done_reason: string
  seed: number | null
  retried?: boolean
}

export interface AnalyseResult {
  query: string
  mode: ModeKey
  mode_label: string
  mode_reason: string
  model: string
  meta: RunMeta
  retrieved: Norm[]
  cited: Norm[]
  analysis: Analysis
  verdict: Verdict
  rules: RuleResult
  markdown: string
  report_file: string | null
  /**
   * 排队等了多久（秒）。**只有同步端点 `/api/v1/analyse` 会填** ——
   * 流式端点有 `queued` 事件，不需要在结果里再报一次。
   * 前端走的是流式，所以这里通常读不到值。
   */
  queued_s?: number | null
  disclaimer: string
}

// --------------------------------------------------------------------------
// 探针
// --------------------------------------------------------------------------
export interface ProbeResult {
  query: string
  mode: ModeKey
  mode_label: string
  mode_reason: string
  threshold: number
  top_score: number
  /** 还差多少分才够门槛。过了门槛则为 0 */
  gap: number
  passed: boolean
  loaded_count: number
  areas: string[]
  norm_file: string
  candidates: Norm[]
}

// --------------------------------------------------------------------------
// 错误
// --------------------------------------------------------------------------
export interface NotCoveredPayload {
  error: 'NOT_COVERED'
  message: string
  hint?: string
  detail: {
    mode: ModeKey
    top_score: number
    threshold: number
    gap: number
    areas: string[]
    norm_count: number
    norm_file: string
  }
}

export interface ApiErrorPayload {
  error: string
  message: string
}

/**
 * `GET /api/v1/models` 里的一项。
 *
 * ⚠️ `label` 是**后端给的**，不是前端拼的 —— 一句"（免费 · 需排队）"里
 * 藏着的是那次部署的配置（有没有配云 key）和这台机器的实际情况（装了什么模型），
 * 前端瞎拼会立刻变成假话。
 */
export interface ModelInfo {
  /** 本项目写法 `<provider>/<model>`；无前缀的是历史遗留，前端不再产生 */
  id: string
  /**
   * 档次名，显示在模型名**前面**。
   * ★ 用户是**按需挑档次**，不是按型号挑 —— "flash / pro / flash-thinking"
   *   这一串对使用者毫无意义，他要回答的只有两个问题：
   *   "案情能不能出本机"、"要快还是要准"。
   */
  tier: string
  /** 上游真实模型名 */
  model: string
  /** 直接显示给人看的一句话，已含代价说明（免费/计费、快/慢、要不要排队） */
  label: string
  note: string
  provider: 'ollama' | 'deepseek' | string
  thinking: boolean
  /** 云端模型在没配 key 时为 false —— **要显示成不可用，而不是从列表里消失** */
  available: boolean
  unavailable_reason: string
  /**
   * 实测表现，后端正则 **每次现读** `out/bench` 的评测结果算出来的。
   *
   * ★ 这些数字**不会**写进 label。原因见 mvp/config.py 的注释：
   *   把会变的数字写死，就是"刑事门槛写死成 14"那个坑的翻版 ——
   *   它不会跟着标定/换模型/换机器变，而**没有人会发现**。
   *   `null` = 这个模型还没跑过评测（那时前端就不显示这一段，而不是显示 0）。
   */
  measured: {
    /** 题集总条数 */
    n: number
    /** 真正跑到模型的条数（其余被检索门槛拒了，**不是模型的错**） */
    ran: number
    /** 被检索门槛拒答的条数 */
    refused: number
    /** 校验闸门通过的条数 */
    gate_passed: number
    /** 一条法条都没引用就下结论的条数（闸门会撤回这种结论） */
    no_cite: number
    /** 单次耗时中位数（秒） */
    elapsed_med: number | null
    /** 题集口径，例如「内置 30 条（民事 15 + 刑事 15）」 */
    scope: string
  } | null
}

export interface ModelsResult {
  models: ModelInfo[]
  /** 服务端默认模型（无前缀 = 本机默认） */
  default: string
  /** 是否允许用户带自己的 key（默认关） */
  allow_user_key: boolean
  /** 本地那一档的实测单次耗时（审计里 elapsed_s 的中位数），用来标"约多少秒" */
  local_per_request_s: number
  cloud: { ok: boolean; configured: boolean; base: string; models: string[]; error: string }
}

/**
 * `GET /api/v1/auth/whoami`。
 *
 * ⚠️ 闸门关着（`legal.auth.enabled: false`）时返回的是
 * `{user: "", authenticated: false}` —— 这是**"不需要登录"**，不是"口令错了"。
 * 前端据此决定要不要弹解锁框：口令错只会是 401，不会是 200。
 */
export interface WhoAmI {
  /** 空串 = 闸门关着 */
  user: string
  authenticated: boolean
  /** 是否数据库用户 */
  dbUser?: boolean
  /** 数据库用户角色 user / admin */
  role?: string
  displayName?: string
}

export interface LoginResult {
  token: string
  user: string
  displayName: string
  role: string
}

// --------------------------------------------------------------------------
// 历史记录（GET /api/v1/reports）
// --------------------------------------------------------------------------
// 列表来自 logs/audit.jsonl（有元数据），正文来自 out/<name>.md。
// 两者一一对应，见 mvp/analyse.py 的 save()。

export interface ReportSummary {
  /** 落盘文件名，形如 20260922-205920.md —— 也是 /report/:name 的入参 */
  name: string
  ts: string | null
  query: string | null
  /** ⚠️ 早期记录没有这个字段，后端回 null，前端要显示「—」而不是崩掉 */
  mode: ModeKey | null
  model: string | null
  confidence: string | null
  /** 校验闸门是否通过 */
  passed: boolean | null
  /** 刑事记录才有罪名；民事为 null */
  charge: string | null
  elapsed_s: number | null
  n_violations: number
  // ---- 可编辑元数据覆盖层（可选，demo 假数据没有）----
  title?: string
  note?: string
  tags?: string[]
  starred?: boolean
  owner?: string | null
  editable?: boolean
  updated_ts?: string | null
  updated_by?: string | null
}

/** PATCH /reports/{name}/meta 请求体（合并语义） */
export interface ReportMetaPatch {
  title?: string
  note?: string
  tags?: string[]
  starred?: boolean
}

export interface ReportListResult {
  total: number
  offset: number
  limit: number
  items: ReportSummary[]
}

export interface ReportDetail {
  name: string
  markdown: string
  /** 对应的审计记录；文件在但审计丢了时为 null */
  meta: ReportSummary & { violations?: string[] } | null
}

// --------------------------------------------------------------------------
// SSE 事件
// --------------------------------------------------------------------------
export interface TopHit {
  id: string
  no: string
  short: string
  charge: string | null
  score: number
}

/**
 * 排队提示。**只在真的要等的时候才会来** —— 不用排队时后端一个事件都不发，
 * 前端那一格由 `markBefore()` 顺带标成完成（所以这里没有"ahead: 0"的情形）。
 */
export interface QueuedPayload {
  /** 排在自己前面的人数（不含正在跑的那个） */
  ahead: number
  /** 全系统正在等的人数（含自己） */
  waiting: number
  /** 单次推理的估计耗时，来自审计里 elapsed_s 的 EMA */
  per_request_s: number
  /** 预计等待秒数，= (ahead + 1) × per_request_s —— 多算的是**正在跑的那一次** */
  eta_s: number
}

export type StageEvent =
  | { event: 'queued'; data: QueuedPayload }
  | { event: 'mode'; data: { mode: ModeKey; label: string; reason: string } }
  | {
      event: 'retrieved'
      data: {
        count: number
        top_score: number
        threshold: number
        passed: boolean
        elapsed_ms: number
        top: TopHit[]
      }
    }
  | { event: 'rejected'; data: NotCoveredPayload }
  | { event: 'generating'; data: { model: string; num_predict: number } }
  | { event: 'verifying'; data: Record<string, never> }
  | { event: 'done'; data: AnalyseResult }
  | { event: 'error'; data: ApiErrorPayload }

// --------------------------------------------------------------------------
// 管理端（/api/v1/admin）
// --------------------------------------------------------------------------

export interface AdminUser {
  username: string
  displayName: string
  role: 'user' | 'admin'
  enabled: boolean
  createdAt: string | null
  updatedAt: string | null
}

export interface AdminStats {
  totalReports: number
  gatePassed: number
  gateBlocked: number
  totalViolations: number
  byMode: Record<string, number>
  byOwner: Record<string, number>
  byDay: Record<string, number>
  totalUsers: number
  enabledUsers: number
}

/** 管理端报告治理列表项 */
export interface AdminReport {
  name: string
  ts: string
  query: string
  mode: string
  passed: boolean | null
  owner: string
  title: string
  deleted: boolean
}

/** 管理端审计条目 */
export interface AdminAuditItem {
  ts: string
  user: string
  action: string
  query: string
  passed: boolean | null
  elapsed_s: number | null
}

/** 法条库条目（治理页用） */
export interface AdminNorm {
  id: string
  no: string
  law: string
  short: string
  text: string
  tags: string[]
  status: string
  effective_from: string
}
