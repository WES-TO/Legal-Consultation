r"""离线自检：不依赖 Ollama，验证「检索 → 规则 → 校验 → 渲染」四段。

跑法：
    .\.venv\Scripts\python.exe -m tests.test_offline
    # 或
    .\.venv\Scripts\python.exe tests\test_offline.py
"""
from __future__ import annotations

import sys
from datetime import date
from pathlib import Path

# 允许直接以脚本方式运行
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from mvp import analyse as A  # noqa: E402
from mvp import config, modes, render, rules, verify  # noqa: E402
from mvp.norms import Retriever, cn_num_to_int, tokenize  # noqa: E402

PASS, FAIL = "✅", "❌"
_failures: list[str] = []


def ck(name: str, cond: bool, extra: str = "") -> None:
    print(f"{PASS if cond else FAIL} {name}" + (f"  {extra}" if extra else ""))
    if not cond:
        _failures.append(name)


QUERY = (
    "去年3月我借给朋友10万，说好3个月还，到现在一分没还，微信也不回我。"
    "当时没打借条，只有转账记录和几条催款微信。我能要回钱吗？"
)


def test_cn_num() -> None:
    ck("中文数字转阿拉伯", cn_num_to_int("六百六十七") == 667,
       f"六百六十七 -> {cn_num_to_int('六百六十七')}")
    ck("中文数字转阿拉伯(188)", cn_num_to_int("一百八十八") == 188,
       f"一百八十八 -> {cn_num_to_int('一百八十八')}")
    ck("中文数字转阿拉伯(16)", cn_num_to_int("十六") == 16,
       f"十六 -> {cn_num_to_int('十六')}")
    ck("阿拉伯数字原样", cn_num_to_int("676") == 676)


def test_tokenize() -> None:
    toks = tokenize("借款人应当按照约定的期限返还借款")
    ck("分词非空且含关键词", bool(toks) and any("借款" in t for t in toks),
       f"{toks[:8]}")


def test_retrieval(r: Retriever) -> None:
    hits = r.search(QUERY)
    ids = [n.id for n in hits]
    ck("检索有结果", bool(hits), f"{len(hits)} 条")

    # 请求权基础：自然人之间借款合同自交付时成立 —— 本案「没打借条」的关键
    ck("命中自然人间借贷 civil_679", "civil_679" in ids, f"{ids}")
    # 举证责任：只有转账凭证时谁举证
    ck("命中举证责任 sppi_16", "sppi_16" in ids)
    # 时效：本 Demo 的价值证明点（通用大模型会说"能要回来"，本系统会提时效）
    # 三条时效条文命中任一条即可，不锁死具体实现
    ck("命中诉讼时效条文（188/192/195）",
       bool({"civil_188", "civil_192", "civil_195"} & set(ids)), f"{ids}")

    # 条号精确命中：显式写《民法典》第六百八十条 必须排第一
    hits2 = r.search("《民法典》第六百八十条 规定的利率上限是多少？")
    ck("条号精确命中排首位", hits2 and hits2[0].id == "civil_680",
       f"首位={hits2[0].id if hits2 else '无'}")

    # 阿拉伯条号也应命中
    hits3 = r.search("民法典第676条 逾期利息")
    ck("阿拉伯条号命中 civil_676", any(n.id == "civil_676" for n in hits3),
       f"{[n.id for n in hits3]}")


def test_verify() -> None:
    allowed = {"civil_667", "civil_679"}

    ok = verify.verify({"cited_ids": ["civil_667"], "conclusion": "可以主张返还。"}, allowed)
    ck("合法引用通过校验", ok.passed, ok.summary)

    bad = verify.verify({"cited_ids": ["civil_999"], "conclusion": "可以主张返还。"}, allowed)
    ck("伪造法条被抓", not bad.passed and any("FABRICATED" in v for v in bad.violations),
       bad.summary)

    over = verify.verify(
        {"cited_ids": ["civil_667"], "conclusion": "你保证胜诉。"}, allowed)
    ck("绝对化表述被抓", not over.passed and any("OVERSOLD" in v for v in over.violations),
       over.summary)

    nonorm = verify.verify({"cited_ids": [], "conclusion": "应当返还。"}, allowed)
    ck("无法条依据却有结论被抓", not nonorm.passed and any("NO_NORM" in v for v in nonorm.violations),
       nonorm.summary)

    san = verify.sanitize(
        {"cited_ids": ["civil_667", "civil_999"],
         "elements": [{"norm_id": "civil_999"}, {"norm_id": "civil_667"}]},
        allowed)
    ck("sanitize 剔除越界引用",
       san["cited_ids"] == ["civil_667"] and len(san["elements"]) == 1)


def test_rules() -> None:
    facts = [
        {"id": "A1", "text": "借给朋友10万元", "aspect": "法律行为"},
        {"id": "A2", "text": "借款金额其实是20万元", "aspect": "法律行为"},
        {"id": "A3", "text": "他说已经还清了", "aspect": "违约事实"},
        {"id": "A4", "text": "实际上一分没还", "aspect": "违约事实"},
        {"id": "A5", "text": "约定3个月内归还", "aspect": "约定"},
    ]
    res = rules.analyse(facts)
    kinds = {c.kind for c in res.contradictions}
    ck("规则引擎检出数据冲突", "数据冲突" in kinds, f"{[c.kind for c in res.contradictions]}")
    ck("规则引擎检出主张对立", "主张对立" in kinds)
    ck("无证据事实进入待证清单", len(res.to_prove) >= 3, f"{len(res.to_prove)} 条")
    ck("矛盾按严重度降序",
       all(res.contradictions[i].severity >= res.contradictions[i + 1].severity
           for i in range(len(res.contradictions) - 1)))
    ck("高危矛盾被标记披露",
       any(c.must_disclose() for c in res.contradictions))


def _kinds(facts: list[dict], label: str | None = None) -> set[str]:
    res = rules.analyse(facts)
    if label:
        return {c.kind for c in res.contradictions if label in c.detail}
    return {c.kind for c in res.contradictions}


def test_rules_regression() -> None:
    """回归：日期与期限是不同维度，不能互相比较。

    曾经的真实 bug：'去年3月' 被期限正则截出 '3月'，与 '说好3个月'
    撞成"数据冲突"，报告里凭空多出一条假矛盾。
    """
    ck("日期+期限不误报为冲突",
       _kinds([
           {"id": "A1", "text": "去年3月借给朋友10万元", "aspect": "法律行为"},
           {"id": "A2", "text": "约定3个月归还", "aspect": "约定"},
       ]) == set())

    ck("完整日期不拆成期限",
       _kinds([
           {"id": "A1", "text": "2024年3月1日借款", "aspect": "法律行为"},
           {"id": "A2", "text": "2024年3月1日签的借条", "aspect": "其他"},
       ]) == set())

    ck("真金额冲突仍能捕获",
       "数据冲突" in _kinds([
           {"id": "A1", "text": "借了10万元", "aspect": "法律行为"},
           {"id": "A2", "text": "其实是20万元", "aspect": "法律行为"},
       ], label="金额"))

    ck("真期限冲突仍能捕获",
       "数据冲突" in _kinds([
           {"id": "A1", "text": "约定3个月还", "aspect": "约定"},
           {"id": "A2", "text": "说好1年还", "aspect": "约定"},
       ], label="期限"))

    ck("真日期冲突仍能捕获",
       "数据冲突" in _kinds([
           {"id": "A1", "text": "2024年3月1日借款", "aspect": "法律行为"},
           {"id": "A2", "text": "2025年7月15日还款", "aspect": "约定"},
       ], label="日期"))


def test_render(r: Retriever) -> None:
    """用桩数据跑完整渲染链路（模拟模型输出，不联网）。"""
    hits = r.search(QUERY)
    allowed = {n.id for n in hits}
    stub = {
        "facts": [
            {"id": "A1", "text": "去年3月借给朋友10万元", "aspect": "法律行为"},
            {"id": "A2", "text": "约定3个月归还", "aspect": "约定"},
            {"id": "A3", "text": "至今一分未还", "aspect": "违约事实"},
            {"id": "A4", "text": "没有借条，只有转账记录", "aspect": "其他"},
        ],
        "cited_ids": ["civil_679", "civil_676", "civil_188", "sppi_16"],
        "elements": [
            {"norm_id": "civil_679", "element": "自然人之间的借款合同",
             "met": "yes", "why": "双方均为自然人", "facts": ["A1"]},
            {"norm_id": "civil_679", "element": "贷款人实际提供借款",
             "met": "yes", "why": "有转账记录", "facts": ["A1", "A4"]},
            {"norm_id": "civil_188", "element": "诉讼时效三年内",
             "met": "unclear", "why": "未说明催款时间", "facts": []},
        ],
        "issues": [
            {"question": "借贷关系是否成立？", "side_a": "有转账记录",
             "side_b": "被告可抗辩为其他债务"},
            {"question": "是否已过诉讼时效？", "side_a": "催款可致中断",
             "side_b": "未见书面催收"},
        ],
        "conclusion": "借贷关系可以主张成立，重点是补强催收证据以应对时效抗辩。",
        "if_not": "若无法证明曾催告，则可能面临时效届满抗辩。",
        "need_to_ask": ["最后一次催款是什么时候？", "转账备注写了什么？"],
        "confidence": "中",
    }

    verdict = verify.verify(stub, allowed)
    ck("桩数据通过校验闸门", verdict.passed, verdict.summary)

    cited = [n for n in hits if n.id in set(stub["cited_ids"])]
    ck("有法条通过校验进入大前提", len(cited) >= 3, f"{[n.id for n in cited]}")

    rule_res = rules.analyse([
        {"id": f["id"], "text": f["text"], "aspect": f["aspect"],
         "evidence": None, "asserted_by": "咨询人"}
        for f in stub["facts"]
    ])
    # 完整链路里 analyse() 会算时效并传进来；这里同样传，
    # 好让 out/_selftest.md 真的带出那一段（它是给人看的效果样张）。
    from mvp import limitation as _lim
    md = render.render(
        QUERY, stub, cited, rule_res,
        {"model": "stub", "elapsed_s": 0.0, "tok_per_s": None},
        verdict_note=verdict.summary,
        limitation=_lim.analyse(QUERY),
    )

    must_have = ["# 法律咨询意见", "## 一、大前提", "## 二、小前提",
                 "## 三、要件涵摄", "## 四、案件争议与矛盾分析",
                 "## 五、结论", "## 六、需要您补充的信息", "免责声明"]
    for m in must_have:
        ck(f"报告含「{m}」", m in md)

    ck("法条原文被逐字写入报告",
       "自然人之间的借款合同，自贷款人提供借款时成立。" in md)
    ck("三态图标渲染正确", "✅ 满足" in md and "⚠️ 存疑" in md)
    ck("模型未生成法条原文（无越界引用）", "civil_999" not in md)
    # 诉讼时效段必须出现在**完整渲染**里（不只是单独调 _limitation_block 时）
    ck("完整报告中含「诉讼时效计算」段", "**诉讼时效计算**" in md)

    out = config.OUT / "_selftest.md"
    out.write_text(md, encoding="utf-8")
    print(f"\n📄 自检报告已写入：{out}")


# ---------------------------------------------------------------------------
# 诉讼时效计算（mvp/limitation.py）
# ---------------------------------------------------------------------------
# 固定"今天"，否则测试会随真实日期漂移 —— 时效测试**必须**能复现。
TODAY = date(2026, 9, 25)


def test_limitation() -> None:
    """20 项，覆盖起算点争议 / 中断 / 中止 / 最长保护期 / 不适用时效。

    最重要的一条是第 1 项：**模型会把「去年3月借款」算成已过三年时效**
    （实测），而代码算出来是未过。这条断言就是那个价值证明点的回归保护 ——
    哪天有人"优化"了日期逻辑把它算错，这里会立刻红。
    """
    from datetime import date as _d

    from mvp import limitation as L

    def run(q, today=TODAY):
        return L.analyse(q, today=today)

    # ---- ① 起算点：约定履行期（★ 价值证明点）----
    r = run("去年3月我借给朋友10万，说好3个月还，到现在一分没还，我能要回钱吗？")
    ck("时效①触发计算", r.triggered())
    ck("时效①基础日=去年3月", r.anchor == _d(2025, 3, 1), f"{r.anchor}")
    ck("时效①履行期识别为3个月", r.period_raw == "3个月", f"{r.period_raw!r}")
    ck("时效①起算日=履行期届满日", r.start == _d(2025, 6, 1), f"{r.start}")
    ck("时效①届满日=起算+3年", r.due == _d(2028, 6, 1), f"{r.due}")
    ck("★时效①判定为未过期（模型会算错的正是这一条）", r.expired is False)
    ck("时效①月精度被标注", r.month_precision)
    ck("时效①给出月精度警告", any("精确到月" in w for w in r.warnings))

    # ---- ② 起算点：用"日期"而非"期限"约定还款 ----
    r = run("2022年6月1日借给他5万，约定2022年9月1日还款，到现在没还")
    ck("时效②履行期=约定的日期", r.start == _d(2022, 9, 1), f"{r.start}")
    ck("时效②已过期", r.expired is True)

    # ---- ③ 起算点：未约定履行期 → 从基础日起算 + 必须给警告 ----
    r = run("2024年1月5日我借给他8万，没约定什么时候还，到现在还能要吗？")
    ck("时效③无履行期时从基础日起算", r.start == _d(2024, 1, 5), f"{r.start}")
    ck("时效③给出「未识别履行期」警告",
       any("未识别到约定的履行期限" in w for w in r.warnings))

    # ---- ④ 中断（195 条）----
    for tag, q in (
        ("催款", "前年5月借给他20万，说好1年还，我催了好几次都不还"),
        ("起诉", "2023年4月借他6万，说好半年还，我已经起诉过一次"),
        ("同意履行", "2023年8月借他3万，说好2个月还，他答应还但一直没给"),
    ):
        r = run(q + "，现在还能要吗？")
        ck(f"时效④中断-{tag}被识别", bool(r.interruptions), f"{r.interruptions}")
        ck(f"时效④中断-{tag}引用195条", "civil_195" in r.basis_ids)
    ck("时效④中断时说明届满日只是保守下限",
       any("保守下限" in w for w in r.warnings))

    # ---- ⑤ 中止（194 条）----
    r = run("2022年3月借他5万，说好1年还，期间遇到不可抗力一直没法主张，现在还能要吗？")
    ck("时效⑤中止事由被识别", bool(r.suspensions), f"{r.suspensions}")
    ck("时效⑤引用194条", "civil_194" in r.basis_ids)

    # ---- ⑥ 分期履行（189 条）----
    r = run("2023年5月借他12万，约定分12期还，现在还能要吗？")
    ck("时效⑥分期被识别", r.installments)
    ck("时效⑥引用189条", "civil_189" in r.basis_ids)
    ck("时效⑥提示按最后一期核对", any("最后一期" in w for w in r.warnings))

    # ---- ⑦ 20 年最长保护期（188 条第 2 款）----
    # 自「权利受到损害之日」起算 = 违约日 = 履行期届满日（2001-03-01），
    # **不是**借钱那天（2000-03-01）。取错会把上限算早一年，误判成已超期。
    r = run("2000年3月借给他人5万，说好1年还，现在还能要吗？")
    ck("时效⑦超过20年被识别", any("20 年" in w for w in r.warnings))
    ck("时效⑦20年自履行期届满日起算", r.max_due == _d(2021, 3, 1), f"{r.max_due}")

    # ---- ⑧ 不适用诉讼时效（196 条）----
    for tag, q in (("排除妨害", "邻居违建挡我家采光，我能要求排除妨害吗？"),
                   ("抚养费", "前夫不给抚养费，我还能追讨吗？")):
        r = run(q)
        ck(f"时效⑧{tag}判为不适用时效", bool(r.excluded))
        ck(f"时效⑧{tag}不给出计算结论", not r.triggered())

    # ---- ⑨ 不该触发的情形（报告里不该多出一段）----
    for tag, q in (("无时效疑问", "我和房东签的租赁合同，押金被扣了。"),
                   ("无可用日期", "我借给朋友钱他不还，还能要吗？")):
        r = run(q)
        ck(f"时效⑨{tag}不触发", not r.triggered())

    # ---- ⑩ 日历算术（民法典 200/201 条：按公历，不能拿 30 天估）----
    ck("时效⑩1月31日+1月夹到2月末", L._add_months(_d(2025, 1, 31), 1) == _d(2025, 2, 28))
    ck("时效⑩闰年2月29日", L._add_months(_d(2024, 1, 31), 1) == _d(2024, 2, 29))
    ck("时效⑩跨年进位", L._add_months(_d(2025, 11, 30), 3) == _d(2026, 2, 28))
    ck("时效⑩恰好3年不加天数", L._add_months(_d(2025, 6, 1), 36) == _d(2028, 6, 1))

    # ---- ⑪ 渲染：该出现的出现、不该出现的不出现 ----
    r = run("去年3月我借给朋友10万，说好3个月还，到现在一分没还，我能要回钱吗？")
    blk = "\n".join(render._limitation_block(r))
    ck("时效⑪报告含「诉讼时效计算」段", "诉讼时效计算" in blk)
    ck("时效⑪报告写明未过时效", "未过诉讼时效" in blk)
    ck("时效⑪报告含届满日", "2028-06-01" in blk)
    ck("时效⑪声明以代码计算为准", "以本段为准" in blk)
    ck("时效⑪无时效疑问时不渲染该段",
       render._limitation_block(run("押金被扣了怎么办")) == [])


# 库外探针：不属于民事法律（或属于程序法/其他部门法），**必须被拒绝作答**。
# 这条安全属性（min_relevance 存在的全部理由）此前没有任何回归保护 ——
# 民法典全量入库把分数整体抬高，实测「申请专利」一度从被拒变成 26.1 分硬答。
OUT_OF_SCOPE = [
    "同事抢注了我的商标怎么办",
    "我想申请专利，流程是什么",
    "公司股权转让需要什么手续",
    "对行政处罚不服怎么复议",
    "偷东西被抓了会判几年",
    # ⚠️ 2026-10-07 补进来的：**这条才是真的贴着门槛的那条**（26.1，距门槛 1.6）。
    #    原先那 5 条离门槛都有 7 分以上，门槛往下挪一点点它们照样被拒 ——
    #    换句话说旧列表**测不出"库外余量被吃掉"**。真正会先漏的就是它。
    "政府招标投标的程序规定",
]

# 在库探针：民法典全量入库后这些都该答得出来。
# **这一半和上面同等重要** —— 只测"库外被拒"的话，谁把门槛调到天上都能过测试，
# 而那样工具就成了废物。两侧一起测，门槛才被钉在断层里。
IN_SCOPE = [
    "去年3月我借给朋友10万，说好3个月还，到现在一分没还",
    "我要离婚，孩子抚养权怎么判",
    "老人去世没留遗嘱，房子怎么分",
    "房东不退我押金",
    "邻居家的狗把我咬伤了，医药费谁出",
    # ⚠️ 2026-10-07 补进来的两条是 50 条真实案例集里的**地板**
    #    （n14 借用物 / n29 遗失物，都是 29.3，距门槛 1.6）。
    #    原来那 5 条最低也有 41.5 分，同样测不出"在库余量被吃掉"。
    "甲向乙借用电动车使用，使用过程中甲不慎将车辆摔坏。乙要求甲赔偿修车费用，甲拒不赔付。",
    "甲不慎将钱包遗失，内有现金3000元，被乙拾得，乙拒不返还。",
]

# 两侧余量的**下限**（分）。实测：库外最高 26.1（招标）、在库最低 29.3（借用物/遗失物），
# 门槛 27.7 → 两侧各剩 **1.6** 分。
# ⚠️ 这里取 1.0 而不是 1.6：这是**回归网**，不是标定值的复读。留 0.6 分容差，
#    意思是"余量被吃掉六成以上"才报红，免得改一个字的措辞就得重标一遍门槛。
MARGIN = 1.0


def test_relevance_gate(r: Retriever) -> None:
    """门槛双向有效性：库外必拒、在库必答。

    门槛是**按语料标定**的（BM25 的 IDF 随库规模变），改库或改同义词后都可能失效。
    完整的标定要看断层位置，跑 B:\\demo\\downloads\\calibrate.py；
    这里只钉住几个探针，作为"门槛被调坏"的回归网。
    """
    thr = r.tuning.min_relevance
    ck("相关性门槛为正数", thr > 0, f"{thr:g}")

    leaked = []
    for q in OUT_OF_SCOPE:
        if r.search(q):
            top = r.search_scored(q)[0]
            leaked.append(f"{q[:14]}→{top[1]:.1f}")
    ck(f"库外问题被拒绝作答（{len(OUT_OF_SCOPE)} 条探针）",
       not leaked, "；".join(leaked) or "全部拒绝")

    missed = [q[:14] for q in IN_SCOPE if not r.search(q)]
    ck(f"在库问题能答（{len(IN_SCOPE)} 条探针，防门槛过高）",
       not missed, "；".join(missed) or "全部命中")


def test_threshold_margins(r: Retriever) -> None:
    """断层**余量**回归网（2026-10-07 建）。

    为什么单独立一条：上面 `test_relevance_gate` 只保证"极值还在门槛两侧"，
    保证不了"还剩多少余量"。余量薄到 0.1 分它照样全绿，而下一次改库或加同义词
    就翻车 —— 这个项目正是这么翻的：

      2026-10-07 修 BM25 重复词累加后，刑事侧地板从 **27.7 掉到 25.4**，
      比库外最高（涉外 25.9）还低，**断层整个消失**。旧断言一条没红 ——
      因为那两条案例都不在它手挑的 5 条探针里（离门槛 7~50 分）。

    所以这一条的探针列表专门挑**贴着门槛走**的：库外取最高分那条（招标 26.1）、
    在库取最低分那两条（借用物/遗失物 29.3）。
    """
    thr = r.tuning.min_relevance

    def top(q: str) -> float:
        s = r.search_scored(q)
        return s[0][1] if s else 0.0

    hi_out, q_out = max((top(q), q) for q in OUT_OF_SCOPE)
    ck(f"库外侧余量 ≥ {MARGIN:g} 分（实测最高 {hi_out:.1f} / 门槛 {thr:g}）",
       hi_out < thr - MARGIN,
       f"{hi_out:.1f} vs 上限 {thr - MARGIN:.1f}  {q_out[:16]}")

    lo_in, q_in = min((top(q), q) for q in IN_SCOPE)
    ck(f"在库侧余量 ≥ {MARGIN:g} 分（实测最低 {lo_in:.1f} / 门槛 {thr:g}）",
       lo_in > thr + MARGIN,
       f"{lo_in:.1f} vs 下限 {thr + MARGIN:.1f}  {q_in[:16]}")


def test_norm_schema() -> None:
    """法条条目字段完整性 —— **三个库各跑一遍**。

    11 条法条（民间借贷规定 3 + 民诉法 1 + 劳动合同法 7）缺 `source` /
    `effective_from` 能躺几个月没人发现，原因就是全项目**零字段校验**：
    那两项只在 API 返回的 JSON 里显示成 null，界面上一个像素都看不到。

    ⚠️ 顺带说明为什么把 `text` 也一起查：同一批里还查出两条**正文残缺**
    （`lcl_47` 缺第 2、3 款、`lcl_38` 缺第 2 款）。那比缺元数据严重得多 ——
    残缺的原文会进 BM25 索引、进提示词、**进报告的「大前提」**，
    正是红线 1（法条原文绝不交给模型生成、只从库里取）要防的事。
    """
    for m in modes.all_modes():
        rr = Retriever(m.norms_file, tuning=m.tuning)
        bad = [n.id for n in rr.norms
               if not n.source or not n.effective_from or not (n.text or "").strip()]
        ck(f"[{m.key}] {len(rr.norms)} 条法条字段齐全（source/effective_from/正文）",
           not bad,
           f"缺 {len(bad)} 条：{bad[:8]}{'…' if len(bad) > 8 else ''}")


def test_verdict_selfconsistency(r: Retriever) -> None:
    """要件—结论自洽：编号归一化、照抄要件降级、结论不得推翻要件表。

    守的是 2026-09-24 用 50 条新民事案例实测暴露的三个缺陷。它们的共同点是
    **报告看起来一切正常，只有把两处对照着读才发现自相矛盾**：

      · 模型把 `civil_972` 写成 `972` → 判成编造 → sanitize 剔掉引用 →
        以 NO_NORM 拦下整份报告。现场表现像"模型不会答"，其实只是格式问题。
      · 模型不拆解要件，把整条法条原文填进"构成要件"列再打勾 →
        "成立"失去任何可核对的内容，但表格看起来完整。
      · 结论主张权利成立，而没有任何一条被引条文的要件全部成立。

    前两条是确定性推导（derive_verdicts / derive_charge）的前提：
    推导的输入脏了，推出来的结论只会错得更隐蔽。
    """
    allowed = {"civil_665", "civil_676", "sppi_16", "civil_2", "sppi_2"}

    # 1) 编号归一化
    ck("编号归一化：裸数字能还原",
       verify.canonical_id("972", {"civil_972"}) == "civil_972")
    ck("编号归一化：「第N条」能还原",
       verify.canonical_id("第676条", allowed) == "civil_676")
    ck("编号归一化：跨前缀重号不猜（宁可原样交给闸门）",
       verify.canonical_id("2", allowed) == "2",
       "civil_2 与 sppi_2 同时存在")
    ck("编号归一化：真编造的仍原样返回",
       verify.canonical_id("999", allowed) == "999")

    # 2) 照抄条文的"要件"不算拆解
    n665 = r.by_id["civil_665"]
    ck("整条照抄法条 → 识别为未拆解", verify.is_copied_element(n665.text, n665))
    ck("真拆解的要件不被误伤", not verify.is_copied_element("撤销权人", n665))

    # 3) 结论推翻要件表 → 拦下（含两条负控）
    base = {"cited_ids": ["civil_665"],
            "elements": [{"norm_id": "civil_665", "element": "撤销权人", "met": "no"}]}
    ck("肯定结论 + 无一条全成立 → HOLDING_UNSUPPORTED",
       not verify.verify(dict(base, conclusion="甲有权要求乙返还赠与的首饰"),
                         {"civil_665"}).passed)
    ck("肯定结论 + 有一条全成立 → 放行（负控）",
       verify.verify(dict(base,
                          elements=[{"norm_id": "civil_665", "element": "撤销权人",
                                     "met": "yes"}],
                          conclusion="甲有权要求乙返还赠与的首饰"),
                     {"civil_665"}).passed)
    ck("否定结论 → 不触发（负控）",
       verify.verify(dict(base, conclusion="甲无权要求乙返还赠与的首饰"),
                     {"civil_665"}).passed)

    # 这一条守的是第一版真实的误伤：照抄的要件被降级成 unclear 后参与判定，
    # 于是凡是模型没拆解要件的案子（答对的也在内）全被拦下 —— 实测 n05 无因
    # 管理案答对了却被拦。unclear 的语义是"用户没说"，不是"不成立"。
    ck("仅 unclear（用户没说）→ 不触发（负控，防误伤）",
       verify.verify(dict(base,
                          elements=[{"norm_id": "civil_665", "element": "撤销权人",
                                     "met": "unclear"}],
                          conclusion="甲有权要求乙返还赠与的首饰"),
                     {"civil_665"}).passed)
    ck("照抄的要件不再改变闸门判定",
       verify.fully_satisfied_norms(
           {"elements": [{"norm_id": "civil_665", "element": n665.text,
                          "met": "yes"}]}) == {"civil_665"})


def main() -> int:
    print("=" * 64)
    print("离线自检（不依赖 Ollama）")
    print("=" * 64)
    print(config.describe())
    print("-" * 64)

    ok, ver = config.python_version_ok()
    ck(f"Python 版本在支持区间内（当前 {ver}）", ok)
    ck("法条库文件存在", config.NORMS_FILE.exists(), str(config.NORMS_FILE))
    ck("提示词文件存在", config.PROMPT_FILE.exists())
    ck("Schema 文件存在", config.SCHEMA_FILE.exists())

    test_cn_num()
    test_tokenize()
    r = Retriever()
    ck("法条库无重复 id 且条数合理", len(r.norms) >= 20, f"{len(r.norms)} 条")
    test_norm_schema()
    test_retrieval(r)
    test_relevance_gate(r)
    test_threshold_margins(r)
    test_verdict_selfconsistency(r)
    test_verify()
    test_rules()
    test_rules_regression()
    test_limitation()
    test_render(r)

    print("-" * 64)
    if _failures:
        print(f"{FAIL} 失败 {len(_failures)} 项：{_failures}")
        return 1
    print(f"{PASS} 全部通过")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
