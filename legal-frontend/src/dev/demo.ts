/**
 * ★ dev-only 假数据。**只在开发模式 + URL 带 `?demo=1` 时生效。**
 *
 * 为什么需要它：后端是两层的（Java 网关 + Python 分析服务），
 * 没起来的时候界面全是空态 —— 而版式和视觉回归恰恰要在**有数据**的界面上做。
 * 这个文件让"不启后端也能看到完整界面"成为可能。
 *
 * 安全性：`main.ts` 里的导入被 `import.meta.env.DEV` 守卫，
 * 生产构建时整个模块会被摇掉，**不会进入产物**。
 *
 * 用法：
 *   /consult?demo=1          刑事样例（含三态要件、闸门未通过）
 *   /consult?demo=reject     拒答样例（法条库未覆盖）
 *   /history?demo=1  /norms  /probe  /report/20260926-121500.md  /system
 *                           都会返回样例响应
 *
 * ⚠️ 已知局限：**SSE 分析流没有假数据**。在 demo 模式下点「开始分析」
 *    仍然会去请求真实后端。要看结果请直接用 `?demo=1`（结果已经注入 store）。
 */
import type {
  AnalyseResult,
  Norm,
  NotCoveredPayload,
  ProbeResult,
  ReportListResult,
} from '@/api/types'
import type { HealthResult } from '@/api/client'
import { useAnalysisStore } from '@/stores/analysis'
import type { Stage } from '@/stores/analysis'

// ─────────────────────────────────────────────────────────────
// 法条
// ─────────────────────────────────────────────────────────────
function norm(p: Partial<Norm> & Pick<Norm, 'id' | 'no' | 'text'>): Norm {
  return {
    law: '中华人民共和国刑法',
    short: '刑法',
    num: null,
    hierarchy: '分则',
    status: '有效',
    tags: [],
    effective_from: '2021-03-01',
    source: null,
    charge: null,
    ...p,
  }
}

const N264 = norm({
  id: 'criminal-264',
  no: '第二百六十四条',
  text: '盗窃公私财物，数额较大的，或者多次盗窃、入户盗窃、携带凶器盗窃、扒窃的，处三年以下有期徒刑、拘役或者管制，并处或者单处罚金；数额巨大或者有其他严重情节的，处三年以上十年以下有期徒刑，并处罚金。',
  num: 264,
  charge: '盗窃罪',
  tags: ['侵犯财产罪'],
  score: 31.4,
})

const N23 = norm({
  id: 'criminal-23',
  no: '第二十三条',
  text: '已经着手实行犯罪，由于犯罪分子意志以外的原因而未得逞的，是犯罪未遂。对于未遂犯，可以比照既遂犯从轻或者减轻处罚。',
  num: 23,
  hierarchy: '总则',
  tags: ['犯罪未遂'],
  score: 18.2,
})

const N13 = norm({
  id: 'criminal-13',
  no: '第十三条',
  text: '一切危害国家主权、领土完整和安全……以及其他危害社会的行为，依照法律应当受刑罚处罚的，都是犯罪，但是情节显著轻微危害不大的，不认为是犯罪。',
  num: 13,
  hierarchy: '总则',
  tags: ['犯罪概念', '但书'],
  score: 11.6,
})

const CIVIL_NORMS: Norm[] = [
  norm({
    id: 'civil-577',
    law: '中华人民共和国民法典',
    short: '民法典',
    no: '第五百七十七条',
    num: 577,
    hierarchy: '合同编',
    text: '当事人一方不履行合同义务或者履行合同义务不符合约定的，应当承担继续履行、采取补救措施或者赔偿损失等违约责任。',
    tags: ['违约责任'],
    score: 29.1,
  }),
  norm({
    id: 'civil-704',
    law: '中华人民共和国民法典',
    short: '民法典',
    no: '第七百零四条',
    num: 704,
    hierarchy: '合同编',
    text: '租赁合同的内容一般包括租赁物的名称、数量、用途、租赁期限、租金及其支付期限和方式、租赁物维修等条款。',
    tags: ['租赁合同'],
    score: 22.4,
  }),
  norm({
    id: 'civil-708',
    law: '中华人民共和国民法典',
    short: '民法典',
    no: '第七百零八条',
    num: 708,
    hierarchy: '合同编',
    text: '出租人应当按照约定将租赁物交付承租人，并在租赁期限内保持租赁物符合约定的用途。',
    tags: ['出租人义务'],
    score: 19.7,
  }),
  norm({
    id: 'civil-733',
    law: '中华人民共和国民法典',
    short: '民法典',
    no: '第七百三十三条',
    num: 733,
    hierarchy: '合同编',
    text: '租赁期限届满，承租人应当返还租赁物。返还的租赁物应当符合按照约定或者根据租赁物的性质使用后的状态。',
    tags: ['返还租赁物'],
    score: 17.3,
  }),
  norm({
    id: 'civil-188',
    law: '中华人民共和国民法典',
    short: '民法典',
    no: '第一百八十八条',
    num: 188,
    hierarchy: '总则编',
    text: '向人民法院请求保护民事权利的诉讼时效期间为三年。法律另有规定的，依照其规定。',
    tags: ['诉讼时效'],
    score: 9.8,
  }),
  norm({
    id: 'civil-1063',
    law: '中华人民共和国民法典',
    short: '民法典',
    no: '第一千零六十三条',
    num: 1063,
    hierarchy: '婚姻家庭编',
    text: '下列财产为夫妻一方的个人财产：（一）一方的婚前财产；（二）一方因受到人身损害获得的赔偿或者补偿；（三）遗嘱或者赠与合同中确定只归一方的财产。',
    tags: ['婚前财产'],
    score: 6.2,
  }),
]

// ─────────────────────────────────────────────────────────────
// 分析结果（刑事样例：三态要件齐全 + 闸门未通过）
// ─────────────────────────────────────────────────────────────
const MARKDOWN = `# 法律分析报告

**咨询内容**：甲在超市将手机藏匿口袋，未结账欲离开，当场被保安查获

**判定模式**：刑事（涉及"藏匿""未结账""保安查获"，指向刑法评价）

---

## 一、大前提：法条原文

> 以下条文由系统从法条库检索并**原文引用**，非模型生成。

**《中华人民共和国刑法》第二百六十四条**

盗窃公私财物，数额较大的，或者多次盗窃、入户盗窃、携带凶器盗窃、扒窃的，处三年以下有期徒刑、拘役或者管制，并处或者单处罚金。

**《中华人民共和国刑法》第二十三条**

已经着手实行犯罪，由于犯罪分子意志以外的原因而未得逞的，是犯罪未遂。对于未遂犯，可以比照既遂犯从轻或者减轻处罚。

---

## 二、小前提：案件事实

| 编号 | 事实 | 类型 |
| --- | --- | --- |
| F1 | 甲将超市手机藏匿于自己口袋 | 行为 |
| F2 | 未结账即欲离开 | 行为 |
| F3 | 当场被超市保安查获 | 结果 |

---

## 三、要件分析

| 法条 | 要件 | 是否成立 | 说明 |
| --- | --- | --- | --- |
| 第264条 | 非法占有目的 | 满足 | 藏匿商品并欲带离，可推知具有排除权利人占有的意思 |
| 第264条 | 秘密窃取 | 存疑 | 是否已脱离超市控制范围不明；未结账即被查获，属控制下的转移 |
| 第264条 | 数额较大 | 存疑 | 手机价值未提供，未达数额标准则不构成本罪 |

---

## 四、争议焦点

**1. 既遂还是未遂？**

- 控方/一方：手机已放入自己口袋，行为人已建立新的占有，应认定既遂。
- 辩方/另一方：尚未走出收银区，财物未脱离超市控制范围，应认定未遂。

---

## 五、结论

现有材料下，**非法占有目的可以认定**，但"是否已经脱离超市控制"与"手机价值是否达到数额较大"均未明确，**无法给出确定性结论**。若鉴定价值达到"数额较大"标准，倾向于认定盗窃罪（未遂）。

**条件分支**：若手机价值未达"数额较大"标准，则不构成盗窃罪，可能按《治安管理处罚法》处理。

---

## 六、需要您补充的信息

1. 该手机的购买价格或鉴定价值是多少？
2. 甲当时是否已走出收银区或超市出口？
3. 甲此前是否有同类行为记录？是否初犯？
4. 是否已与超市达成和解或赔偿？
`

const RESULT: AnalyseResult = {
  query: '甲在超市将手机藏匿口袋，未结账欲离开，当场被保安查获',
  mode: 'criminal',
  mode_label: '刑事',
  mode_reason: '出现"藏匿""未结账""当场查获"，指向刑法上的财产犯罪评价',
  model: 'qwen2.5:7b-instruct',
  meta: {
    elapsed_s: 42.7,
    eval_count: 612,
    prompt_eval_count: 1240,
    tok_per_s: 14.3,
    model: 'qwen2.5:7b-instruct',
    done_reason: 'stop',
    seed: 42,
  },
  retrieved: [N264, N23, N13],
  cited: [N264, N23],
  analysis: {
    facts: [
      { id: 'F1', text: '甲将超市手机藏匿于自己口袋', aspect: '行为' },
      { id: 'F2', text: '未结账即欲离开', aspect: '行为' },
      { id: 'F3', text: '当场被超市保安查获', aspect: '结果' },
    ],
    cited_ids: ['criminal-264', 'criminal-23'],
    elements: [
      {
        norm_id: 'criminal-264',
        element: '非法占有目的',
        met: 'yes',
        why: '藏匿商品并欲带离，可推知具有排除权利人占有的意思',
      },
      {
        norm_id: 'criminal-264',
        element: '秘密窃取',
        met: 'unclear',
        why: '是否已脱离超市控制范围不明；未结账即被查获，属控制下的转移',
      },
      {
        norm_id: 'criminal-264',
        element: '数额较大',
        met: 'unclear',
        why: '手机价值未提供，未达数额标准则不构成本罪',
      },
      {
        norm_id: 'criminal-23',
        element: '意志以外原因未得逞',
        met: 'yes',
        why: '被保安当场查获，属行为人意志以外的原因',
      },
    ],
    issues: [
      {
        question: '既遂还是未遂？',
        side_a: '手机已放入自己口袋，行为人已建立新的占有，应认定既遂。',
        side_b: '尚未走出收银区，财物未脱离超市控制范围，应认定未遂。',
      },
    ],
    conclusion:
      '现有材料下，非法占有目的可以认定，但"是否已经脱离超市控制"与"手机价值是否达到数额较大"均未明确，无法给出确定性结论。若鉴定价值达到"数额较大"标准，倾向于认定盗窃罪（未遂）。',
    if_not: '若手机价值未达"数额较大"标准，则不构成盗窃罪，可能按《治安管理处罚法》处理。',
    need_to_ask: [
      '该手机的购买价格或鉴定价值是多少？',
      '甲当时是否已走出收银区或超市出口？',
      '甲此前是否有同类行为记录？是否初犯？',
      '是否已与超市达成和解或赔偿？',
    ],
    confidence: '中',
    charge: '盗窃罪',
  },
  verdict: {
    passed: false,
    violations: [
      '要件「秘密窃取」为存疑，但结论含"倾向于认定"的定罪表述，事实完整度不足',
    ],
    summary: '1 项告警',
  },
  rules: {
    contradictions: [
      {
        kind: '事实不一致',
        detail: '"未结账欲离开"与"当场被查获"对行为阶段描述不同，影响既未遂判断',
        severity: 2,
        source: '单方陈述',
        must_disclose: true,
      },
    ],
    to_prove: ['手机价值', '是否脱离超市控制范围'],
    unilateral: ['全部事实均来自单方陈述'],
  },
  markdown: MARKDOWN,
  report_file: '20260926-121500.md',
  disclaimer: '本报告由本地模型生成，仅供参考，不构成法律意见。',
}

const REJECT: NotCoveredPayload = {
  error: 'NOT_COVERED',
  message: '法条库未覆盖该问题类型',
  hint: '可以换一种问法，或补充更具体的事实',
  detail: {
    mode: 'civil',
    top_score: 12.8,
    threshold: 27,
    gap: 14.2,
    areas: ['民法典', '劳动合同法', '民间借贷规定', '刑法'],
    norm_count: 1777,
    norm_file: 'civil.md',
  },
}

const PROBE: ProbeResult = {
  query: '房东不退我押金怎么办',
  mode: 'civil',
  mode_label: '民事',
  mode_reason: '涉及租赁合同项下的返还义务，属民事纠纷',
  threshold: 14,
  top_score: 21.6,
  gap: 0,
  passed: true,
  loaded_count: 1271,
  areas: ['民法典', '劳动合同法', '民间借贷规定'],
  norm_file: 'civil.md',
  candidates: [
    { ...CIVIL_NORMS[0]!, id: 'civil-577', no: '第五百七十七条', score: 21.6, over_threshold: true },
    { ...CIVIL_NORMS[1]!, id: 'civil-733', no: '第七百三十三条', score: 19.4, over_threshold: true },
    { ...CIVIL_NORMS[2]!, id: 'civil-708', no: '第七百零八条', score: 12.8, over_threshold: false },
    { ...CIVIL_NORMS[3]!, id: 'civil-704', no: '第七百零四条', score: 11.2, over_threshold: false },
    { ...CIVIL_NORMS[4]!, id: 'civil-188', no: '第一百八十八条', score: 7.6, over_threshold: false },
  ],
}

const HISTORY: ReportListResult = {
  total: 42,
  offset: 0,
  limit: 20,
  items: [
    {
      name: '20260926-121500.md',
      ts: '2026-09-26T12:15:00',
      query: '甲在超市将手机藏匿口袋，未结账欲离开，当场被保安查获',
      mode: 'criminal',
      model: 'qwen2.5:7b-instruct',
      confidence: '中',
      passed: false,
      charge: '盗窃罪',
      elapsed_s: 42.7,
      n_violations: 1,
    },
    {
      name: '20260926-104233.md',
      ts: '2026-09-26T10:42:33',
      query: '房东不退我押金怎么办',
      mode: 'civil',
      model: 'qwen2.5:7b-instruct',
      confidence: '高',
      passed: true,
      charge: null,
      elapsed_s: 28.1,
      n_violations: 0,
    },
    {
      name: '20260925-210118.md',
      ts: '2026-09-25T21:01:18',
      query: '实习期间公司不签合同，我该怎么维权',
      mode: 'civil',
      model: 'qwen2.5:7b-instruct',
      confidence: '中',
      passed: true,
      charge: null,
      elapsed_s: 35.6,
      n_violations: 0,
    },
    {
      name: '20260925-194402.md',
      ts: '2026-09-25T19:44:02',
      query: '在网上被人造谣骂了，能要求删帖赔偿吗',
      mode: 'civil',
      model: 'qwen2.5:3b-instruct',
      confidence: '低',
      passed: false,
      charge: null,
      elapsed_s: 19.8,
      n_violations: 3,
    },
    {
      name: '20260924-162055.md',
      ts: '2026-09-24T16:20:55',
      query: '兼职被拖欠工资，没有书面协议能要回来吗',
      mode: 'civil',
      model: 'qwen2.5:7b-instruct',
      confidence: '高',
      passed: true,
      charge: null,
      elapsed_s: 31.2,
      n_violations: 0,
    },
    {
      name: '20260923-091500.md',
      ts: '2026-09-23T09:15:00',
      query: '这个法律问题我需要咨询一下',
      mode: null,
      model: null,
      confidence: null,
      passed: null,
      charge: null,
      elapsed_s: null,
      n_violations: 0,
    },
  ],
}

const HEALTH: HealthResult = {
  ok: true,
  gateway: { service: 'legal-gateway', port: 8080, ok: true },
  analysis: {
    ok: true,
    ollama: { ok: true, host: 'http://127.0.0.1:11434', models: ['qwen2.5:7b-instruct', 'qwen2.5:3b-instruct'], error: '' },
    norms: {
      civil: { count: 1271, threshold: 27 },
      criminal: { count: 506, threshold: 14 },
    },
    model: 'qwen2.5:7b-instruct',
    num_predict: 2048,
  },
}

/**
 * 四个阶段都走完的样子（结果已经在手时的正常状态）。
 * 最后一格故意给 fail —— 它对应的正是 verdict.passed=false，
 * 这样时间线上的朱砂叉和结果卡片里的「校验闸门：有告警」是一致的。
 */
const STAGES: Stage[] = [
  { key: 'mode', label: '识别问题类型', state: 'done', detail: '刑事' },
  { key: 'retrieved', label: '检索法条库', state: 'done', detail: '命中 3 条 · 最高 31.4' },
  {
    key: 'generating',
    label: '模型分析',
    state: 'done',
    detail: 'qwen2.5:7b-instruct · 14.3 tok/s',
  },
  { key: 'verifying', label: '校验闸门', state: 'fail', detail: '1 项告警' },
]

// ─────────────────────────────────────────────────────────────
// 装配：fetch 垫片 + store 注入
// ─────────────────────────────────────────────────────────────

function jsonResponse(data: unknown, status = 200): Response {
  return new Response(JSON.stringify(data), {
    status,
    headers: { 'Content-Type': 'application/json' },
  })
}

/** 命中就返回样例，未命中返回 null（交给真实 fetch） */
function route(pathname: string, method: string): unknown | null {
  if (method === 'GET') {
    if (pathname === '/api/v1/health') return HEALTH
    if (pathname === '/api/v1/reports') return HISTORY
    if (pathname.startsWith('/api/v1/reports/')) {
      return { name: RESULT.report_file, markdown: MARKDOWN, meta: HISTORY.items[0] }
    }
    if (pathname === '/api/v1/norms') {
      return {
        mode: 'civil',
        total: 1271,
        offset: 0,
        limit: 20,
        norm_file: 'civil.md',
        items: CIVIL_NORMS,
      }
    }
  }
  if (method === 'POST' && pathname === '/api/v1/search') return PROBE
  return null
}

export function installDemo(): void {
  if (!import.meta.env.DEV) return

  const realFetch = window.fetch.bind(window)
  window.fetch = async (input: RequestInfo | URL, init?: RequestInit) => {
    const raw =
      typeof input === 'string' ? input : input instanceof URL ? input.toString() : input.url
    const url = new URL(raw, location.origin)
    const hit = route(url.pathname, (init?.method ?? 'GET').toUpperCase())
    if (hit !== null) return jsonResponse(hit)
    return realFetch(input, init)
  }

  // 结果直接注入 store：这样结果区不必等 SSE 就能渲染
  const store = useAnalysisStore()
  store.query = RESULT.query
  store.mode = 'auto'
  store.stages = STAGES
  if (new URLSearchParams(location.search).get('demo') === 'reject') {
    store.rejected = REJECT
  } else {
    store.result = RESULT
  }

  // eslint-disable-next-line no-console
  console.info('[demo] 假数据已启用（仅开发模式）。点「开始分析」仍会请求真实后端。')
}
