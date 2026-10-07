"""刑事模式离线自检：不依赖 Ollama，验证「刑法库 / 检索 / 校验 / 渲染 / 模式判定」。

跑法：
    .\\.venv\\Scripts\\python.exe -m tests.test_criminal
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from mvp import analyse as A  # noqa: E402
from mvp import config, mode_detect, modes, render, rules, verify  # noqa: E402
from mvp.norms import Retriever  # noqa: E402

PASS, FAIL = "✅", "❌"
_failures: list[str] = []


def ck(name: str, cond: bool, extra: str = "") -> None:
    print(f"{PASS if cond else FAIL} {name}" + (f"  {extra}" if extra else ""))
    if not cond:
        _failures.append(name)


QUERY = "甲开车在地下车库，在拐角处，不小心把一个在任何人难以知晓的地方睡觉的保洁阿姨给撞死了，该如何定性？"


def _retr() -> Retriever:
    m = modes.get("criminal")
    return Retriever(m.norms_file, tuning=m.tuning)


def test_library(r: Retriever) -> None:
    ck("刑法库条数合理（452 主条 + 之一）", len(r.norms) >= 452, f"{len(r.norms)} 条")
    ids = [n.id for n in r.norms]
    ck("无重复 id", len(ids) == len(set(ids)))
    subs = [i for i in ids if "." in i]
    ck("包含「之一」条文（共 53 条）", len(subs) >= 50, f"{len(subs)} 条")

    # 关键条文必须与权威原文一致（逐字）
    must = {
        "crim_16": "不能预见",
        "crim_233": "过失致人死亡",
        "crim_133": "交通运输管理法规",
        "crim_133.1": "醉酒驾驶",
        "crim_264": "盗窃公私财物",
        "crim_20": "正当防卫",
    }
    for nid, frag in must.items():
        n = r.get(nid)
        ck(f"{nid} 原文含「{frag}」", bool(n) and frag in n.text)

    n133 = r.get("crim_133")
    ck("条文带罪名（交通肇事罪）",
       bool(n133) and n133.charge == "交通肇事罪", getattr(n133, "charge", None))


def test_retrieval(r: Retriever) -> None:
    hits = r.search(QUERY)
    ids = [n.id for n in hits]
    ck("撞死人案例有检索结果", bool(hits), f"{len(hits)} 条")
    ck("命中过失致人死亡罪 crim_233", "crim_233" in ids, f"{ids}")
    ck("命中意外事件 crim_16", "crim_16" in ids)

    cases = [
        ("醉驾被抓会怎么判", "crim_133.1"),
        ("他偷了我手机", "crim_264"),
        ("网上被骗了3万", "crim_266"),
        ("打架把对方打成轻伤", "crim_234"),
        ("别人先动手我反击算正当防卫吗", "crim_20"),
    ]
    for q, expect in cases:
        h = r.search(q)
        ck(f"检索命中 {expect}", expect in [n.id for n in h], q)


def test_relevance_gate(r: Retriever) -> None:
    """库外问题必须被拒 —— 刑事误答的代价比民事更大。"""
    for q in ["我买的房子漏水了", "股票亏了能告券商吗", "朋友欠我5万不还"]:
        ck(f"库外问题被拒：{q}", not r.search(q), f"最高分 {r.last_top_score:.1f}")


# 贴着门槛走的探针（2026-10-07 建）。上面那 3 条离门槛有十几分，
# **测不出"余量被吃掉"** —— 门槛往下挪几分它们照样被拒。
CRIM_OUT_OF_SCOPE = [
    # 全项目离刑事门槛最近的问题：25.9，距 26.5 只有 0.6 分。
    "外国人跟我打官司适用哪国法律",
    "政府招标投标的程序规定",
]

# 在库那一侧取 50 条真实案例集里的**地板**（k79/k81，都是 27.7），
# 外加 k90 —— 它是 2026-10-07"BM25 去重把地板打到库外之下"的真案例
# （去重后 25.4 < 库外最高 25.9，断层消失），修法是补一条加权规则，
# 见 CRIMINAL_PRIORITY_RULES 末组。这条现在是回归哨兵：
# 谁把那条规则删了，它立刻掉出门槛，这条断言就红。
CRIM_IN_SCOPE = [
    "甲聚众多人斗殴，打斗过程中甲将对方一人打成重伤。",
    "甲私自砍伐自家自留山上的树木，没有办理采伐许可证，采伐数量较大。",
]

# 两侧余量的下限（分）。实测：库外最高 25.9、在库最低 27.7 → 门槛 26.5 下
# 分别剩 **0.6 / 1.2** 分。这里取 0.5 —— 刑事侧上余量本来就只有 0.6，
# 这是如实记录下界，不是保守。
MARGIN = 0.5


def test_threshold_margins(r: Retriever) -> None:
    """断层**余量**回归网（2026-10-07 建）。理由与民事侧同名函数相同。

    民事侧余量是 1.6/1.6，刑事侧只有 **0.6/1.2** —— 更薄，所以更该钉住。
    """
    thr = r.tuning.min_relevance

    def top(q: str) -> float:
        s = r.search_scored(q)
        return s[0][1] if s else 0.0

    hi_out, q_out = max((top(q), q) for q in CRIM_OUT_OF_SCOPE)
    ck(f"库外侧余量 ≥ {MARGIN:g} 分（实测最高 {hi_out:.1f} / 门槛 {thr:g}）",
       hi_out < thr - MARGIN,
       f"{hi_out:.1f} vs 上限 {thr - MARGIN:.1f}  {q_out[:16]}")

    lo_in, q_in = min((top(q), q) for q in CRIM_IN_SCOPE)
    ck(f"在库侧余量 ≥ {MARGIN:g} 分（实测最低 {lo_in:.1f} / 门槛 {thr:g}）",
       lo_in > thr + MARGIN,
       f"{lo_in:.1f} vs 下限 {thr + MARGIN:.1f}  {q_in[:16]}")


def test_verify(r: Retriever) -> None:
    allowed = {"crim_233", "crim_16"}
    ok = verify.verify(
        {"cited_ids": ["crim_233"], "elements": [], "conclusion": "可能构成过失致人死亡罪。"},
        allowed, banned=modes.CRIMINAL.banned_phrases)
    ck("合法引用通过校验", ok.passed, ok.summary)

    bad = verify.verify({"cited_ids": ["crim_999"], "elements": [], "conclusion": "构成犯罪。"},
                        allowed, banned=modes.CRIMINAL.banned_phrases)
    ck("伪造条文被抓", not bad.passed and any("FABRICATED" in v for v in bad.violations))

    # 刑事特有：不能承诺"肯定无罪""一定判缓刑"
    over = verify.verify({"cited_ids": ["crim_233"], "elements": [],
                          "conclusion": "他一定判缓刑。"},
                         allowed, banned=modes.CRIMINAL.banned_phrases)
    ck("刑事绝对化表述被抓（一定判缓刑）",
       not over.passed and any("OVERSOLD" in v for v in over.violations), over.summary)

    # possible_charges 越界也要拦
    pc = verify.verify(
        {"cited_ids": ["crim_233"], "elements": [],
         "possible_charges": [{"charge": "某某罪", "norm_id": "crim_999"}],
         "conclusion": "待定。"},
        allowed, banned=modes.CRIMINAL.banned_phrases)
    ck("备选罪名越界被抓", not pc.passed and any("FABRICATED" in v for v in pc.violations))

    san = verify.sanitize(
        {"cited_ids": ["crim_233", "crim_999"],
         "elements": [{"norm_id": "crim_999"}, {"norm_id": "crim_233"}],
         "possible_charges": [{"charge": "A", "norm_id": "crim_999"},
                              {"charge": "B", "norm_id": "crim_233"}]},
        allowed)
    ck("sanitize 同时清掉越界的 cited/elements/possible_charges",
       san["cited_ids"] == ["crim_233"] and len(san["elements"]) == 1
       and len(san["possible_charges"]) == 1)


def test_render(r: Retriever) -> None:
    hits = r.search(QUERY)
    allowed = {n.id for n in hits}
    stub = {
        "facts": [
            {"id": "A1", "text": "甲在地下车库开车撞死保洁阿姨", "aspect": "危害结果"},
            {"id": "A2", "text": "甲无法预见该处有人睡觉", "aspect": "主观状态"},
        ],
        "cited_ids": ["crim_16", "crim_233"],
        "elements": [
            {"norm_id": "crim_233", "element": "主观方面", "met": "unclear",
             "why": "是否应当预见存疑", "facts": ["A2"]},
            {"norm_id": "crim_233", "element": "客观方面", "met": "yes",
             "why": "有致死结果与因果", "facts": ["A1"]},
        ],
        "possible_charges": [
            {"charge": "过失致人死亡罪", "norm_id": "crim_233", "reason": "需判断预见可能性"},
        ],
        "charge": "",
        "sentencing": [{"factor": "自首", "direction": "从轻", "basis": "用户未提及，待确认"}],
        "issues": [{"question": "甲对被害人位置是否有预见可能性？",
                    "side_a": "封闭车库拐角，难以预见", "side_b": "驾驶人应尽高度注意义务"}],
        "conclusion": "关键取决于预见可能性；若不能预见，属意外事件。",
        "if_not": "若能证明应当预见，则可能构成过失致人死亡罪。",
        "need_to_ask": ["车库该处是否有警示标识？"],
        "confidence": "中",
    }
    verdict = verify.verify(stub, allowed, banned=modes.CRIMINAL.banned_phrases)
    ck("桩数据通过校验闸门", verdict.passed, verdict.summary)

    cited = [n for n in hits if n.id in set(stub["cited_ids"])]
    md = render.render(QUERY, stub, cited, rules.analyse([]),
                       {"model": "stub", "elapsed_s": 0.0, "tok_per_s": None},
                       verdict_note=verdict.summary, mode=modes.CRIMINAL)

    for m in ["# 刑事法律意见", "## 一、大前提：刑法条文", "## 二、案件事实",
              "## 三、四要件分析", "## 四、罪名认定与竞合", "## 五、量刑情节",
              "## 六、争议焦点与矛盾分析", "## 七、结论", "## 八、需要您补充的信息",
              "免责声明"]:
        ck(f"刑事报告含「{m}」", m in md)

    ck("刑法原文被逐字写入", "不能预见的原因所引起的" in md)
    ck("四要件图标渲染正确", "✅ 满足" in md or "⚠️ 存疑" in md)
    ck("罪名栏展示【罪名】", "【不可抗力和意外事件】" in md)
    ck("刑事免责声明生效（非民事措辞）", "个案辩护" in md)
    ck("未越界引用", "crim_999" not in md)

    out = config.OUT / "_selftest_criminal.md"
    out.write_text(md, encoding="utf-8")
    print(f"\n📄 刑事自检报告已写入：{out}")


def _decide(q: str, retrievers: dict) -> mode_detect.Decision:
    """复现 CLI 的完整判定：关键词打分 + 检索第二意见。

    两者缺一不可 —— 关键词层对「别人先动手我反击」（不含"正当防卫"）
    和「商标被抢注」（含"被抢"）都会判错，靠检索层纠正回来。
    测试必须走完整路径，否则测的是一个线上不存在的简化版。

    ⚠️ 三个模式都要跑检索 —— 第二意见是"判定的那边查不到、别处查得到就改判"，
    漏跑一个模式会让判定结果与线上不一致。
    """
    d = mode_detect.detect(q)
    return mode_detect.refine_by_retrieval(
        d, ok={k: bool(r.search(q)) for k, r in retrievers.items()})


def test_mode_detect(civil: Retriever, criminal: Retriever) -> None:
    rets = {"civil": civil, "criminal": criminal}
    cases = [
        ("甲开车在地下车库撞死一个保洁阿姨，如何定性", "criminal"),
        ("醉驾会判多久", "criminal"),
        ("他偷了我手机", "criminal"),
        ("有人骗我钱", "criminal"),
        ("能判缓刑吗", "criminal"),
        # 下面两条关键词层会判错，必须靠检索第二意见救回来
        ("别人先动手我反击", "criminal"),
        ("商标被抢注怎么办", "civil"),
        ("朋友欠我5万不还", "civil"),
        ("离婚孩子抚养权怎么判", "civil"),
        ("房东不退押金", "civil"),
        ("公司不签劳动合同辞退我", "civil"),
        ("我买的房子漏水", "civil"),
    ]
    for q, expect in cases:
        d = _decide(q, rets)
        ck(f"模式判定 {expect}：{q[:16]}", d.mode == expect, d.reason)

    # ---- 程序档：问"程序上怎么办"的必须进 procedure，而不是 criminal ----
    # 这几条以前全部落到 criminal（`取保候审`/`逮捕` 都在 STRONG_CRIME 里），
    # 然后被刑事库拒答 —— 因为取保候审/拘留/逮捕都在刑诉法里，刑法库一条没有。
    proc = Retriever(modes.get("procedure").norms_file,
                     tuning=modes.get("procedure").tuning)
    rets_proc = {"civil": civil, "criminal": criminal, "procedure": proc}
    for q in ("我哥被刑拘了能取保候审吗", "我弟弟被抓了，能不能保释出来",
              "请律师能不能会见", "检察院不起诉是什么意思"):
        d = _decide(q, rets_proc)
        ck(f"模式判定 procedure：{q[:16]}", d.mode == "procedure", d.reason)

    # 反向：纯定罪的不能因为顺带提了句程序就改判 —— 实体优先
    for q in ("甲抢劫乙，怎么判", "他偷了我手机"):
        d = _decide(q, rets_proc)
        ck(f"模式判定 criminal（不被程序词抢走）：{q[:14]}",
           d.mode == "criminal", d.reason)


def test_derive_charge(r: Retriever) -> None:
    """确定罪名由要件表推导，与模型是否填 charge 无关。

    这组是纯逻辑，不调模型 —— 正因为模型填 charge 的稳定性只有 1/5~3/5，
    这个推导才必须由离线测试锁住，不能靠跑几次模型"看着对"。
    """
    hits = r.search(QUERY)
    by_id = {n.id: n for n in hits}
    if "crim_233" not in by_id:
        ck("推导罪名：检索未召回 crim_233，跳过", False, "检索结果变了？")
        return

    def mk(mets: dict[str, str]) -> dict:
        return {"elements": [{"norm_id": "crim_233", "element": e, "met": m, "why": ""}
                             for e, m in mets.items()]}

    ck("推导罪名：三个 yes + 一个 unclear，无 no → 认定",
       A.derive_charge(mk({"犯罪主体": "yes", "犯罪客体": "yes",
                           "主观方面": "unclear", "客观方面": "yes"}), hits)
       == by_id["crim_233"].charge,
       A.derive_charge(mk({"犯罪主体": "yes", "犯罪客体": "yes",
                           "主观方面": "unclear", "客观方面": "yes"}), hits))

    ck("推导罪名：出现 no → 不认定",
       A.derive_charge(mk({"犯罪主体": "yes", "犯罪客体": "yes",
                           "主观方面": "no", "客观方面": "yes"}), hits) == "")

    ck("推导罪名：无罪名条文（意外事件）不参与认定",
       A.derive_charge({"elements": [{"norm_id": "crim_16", "element": "客观方面",
                                      "met": "yes", "why": ""}]}, hits) == "")

    ck("推导罪名：要件为空 → 不认定",
       A.derive_charge({"elements": []}, hits) == "")

    # 回归：总则的【过失犯罪】(crim_15)、【故意犯罪】(crim_14) 以「罪」结尾，
    # 但它们是概念不是罪名。曾靠只判「罪」字放行，导致 charge 连续 5 次
    # 填出「过失犯罪」—— 由 tools/consistency.py 的批量数据抓到。
    for nid in ("crim_14", "crim_15"):
        n = next((x for x in r.norms if x.id == nid), None)
        if n is not None:
            ck(f"罪名判据：总则概念 {nid}【{n.charge}】不算罪名",
               not verify.is_charge_name(n))
    ck("罪名判据：交通肇事罪（分则）算罪名",
       all(verify.is_charge_name(x) for x in r.norms
           if x.id == "crim_133") if any(x.id == "crim_133" for x in r.norms)
       else False)

    # 直接用总则条文做要件判断，不得推出罪名
    ck("推导罪名：只判总则条文（过失犯罪）→ 不认定",
       A.derive_charge({"elements": [
           {"norm_id": "crim_15", "element": "客观方面", "met": "yes", "why": ""},
       ]}, hits) == "")

    # 竞合：两个带罪名的条文都没有 no → 不硬认一个，交给 possible_charges
    both = {"elements": [
        {"norm_id": "crim_233", "element": "客观方面", "met": "yes", "why": ""},
        {"norm_id": "crim_133", "element": "客观方面", "met": "yes", "why": ""},
    ]}
    ck("推导罪名：两个候选（竞合）→ 不认定",
       A.derive_charge(both, hits) == "")


def test_related_norms(r: Retriever) -> None:
    """前提性定义条文靠「关联声明」进入大前提，而不是靠字面检索。

    这是本库唯一的跨法依赖：《道路交通安全法》第一百一十九条定义「道路」，
    而交通肇事罪以「事发地属于道路」为前提。它必须能被带出来，
    否则用户不提「道路」时（恰恰是最需要它的时候）模型无从判断。
    """
    n133 = r.get("crim_133")
    ck("交通肇事罪声明了关联条文 traffic_119",
       bool(n133) and "traffic_119" in (getattr(n133, "related", None) or []),
       str(getattr(n133, "related", None)))

    rel = r.get("traffic_119")
    ck("道交法「道路」定义在库", bool(rel) and "是指公路、城市道路" in (rel.text if rel else ""))
    ck("「道路」定义不被当成罪名", bool(rel) and not verify.is_charge_name(rel))

    # 纯字面检索给它的分数 —— 这条断言记录了「为什么必须有关联机制」。
    # 若哪天检索改好了能自然召回，这里会失败，是**好事**，提醒可以撤掉机制。
    scored = dict((n.id, s) for n, s in r.search_scored(QUERY))
    ck("字面检索召回不了「道路」定义（关联机制存在的理由）",
       scored.get("traffic_119", 0.0) == 0.0, f"得分 {scored.get('traffic_119', 0.0)}")

    hits = {n.id for n in r.search(QUERY)}
    ck("但 search() 命中里带出了它", "traffic_119" in hits)
    ck("带出的条文可被引用（在 allowed 集合内）",
       all(n.id in {x.id for x in r.search(QUERY)} for n in r.search(QUERY)))


def test_unbacked_charge(r: Retriever) -> None:
    """结论点名了没有条文支撑的罪名 —— 大前提撑不住结论。

    纯逻辑，不调模型。用例全部来自实测（tools/benchmark.py 那 30 条的
    真实失败），这条检查就是照着它们设计出来的 —— 不是想象出来的规则。
    """
    vocab: set[str] = set()
    for n in r.norms:
        vocab |= verify.mentioned_charges(n)
    charge_of = {n.id: verify.charge_names(n) for n in r.norms}

    # k04 原型：案情是投毒杀人，引用的却只有【非法拘禁罪】，结论写「未构成故意杀人罪」
    k04 = {"conclusion": "未构成故意杀人罪。", "cited_ids": ["crim_238"]}
    ck("未支撑罪名：结论点名故意杀人罪但只引了非法拘禁罪",
       "故意杀人罪" in verify.unbacked_charges(k04, vocab, charge_of))

    # k03 原型：结论「构成盗窃罪」，引用的却是 crim_287【利用计算机实施犯罪的提示性规定】
    k03 = {"conclusion": "甲的行为构成盗窃罪。", "cited_ids": ["crim_287"]}
    ck("未支撑罪名：引用了一条无关条文",
       "盗窃罪" in verify.unbacked_charges(k03, vocab, charge_of))

    # 引对了就不该报
    ck("未支撑罪名：引了盗窃罪条文(C264)则不报",
       not verify.unbacked_charges(
           {"conclusion": "构成盗窃罪。", "cited_ids": ["crim_264"]}, vocab, charge_of))

    # charge 字段本身算支撑
    ck("未支撑罪名：charge 字段算支撑",
       not verify.unbacked_charges(
           {"conclusion": "构成盗窃罪。", "cited_ids": [], "charge": "盗窃罪"},
           vocab, charge_of))

    # possible_charges **不算**支撑 —— 那是模型自己列的备选罪名，不是报告里的法条依据。
    # 第一版把它算成支撑，结果模型只要把结论里的罪名同时塞进备选表就绕过了检查。
    ck("未支撑罪名：possible_charges 不算支撑",
       "盗窃罪" in verify.unbacked_charges(
           {"conclusion": "可能构成盗窃罪。", "cited_ids": [],
            "possible_charges": [{"charge": "盗窃罪", "reason": "x"}]},
           vocab, charge_of))

    # 泛称/总则概念不能被当成罪名（否则「不构成犯罪」会天天误报）
    for txt in ("甲的行为不构成犯罪。", "本案不涉及共同犯罪。",
                "需判断是故意犯罪还是过失犯罪。"):
        ck(f"未支撑罪名：泛称不误报「{txt[:8]}…」",
           not verify.unbacked_charges(
               {"conclusion": txt, "cited_ids": []}, vocab, charge_of))

    # ---- 原「已知盲区」，2026-09-25 已修 ----
    # 这里原来是一条**故意留着会通过**的断言：第 114 条只存了「放火罪」，
    # 同条正文里的决水/爆炸/投放危险物质/以危险方法危害公共安全认不出来，
    # 所以 k14 那种写法漏报。注释里写着
    #「哪天引入两高《罪名规定》的完整词表，这条断言会变红」——
    # 结果真正的解法比预想便宜：**罪名本来就写在条文正文的【】标记里，
    # 只是原先只读了 `charge` 一个字段**。改用 `charge_names()` 读全部标记后，
    # 词表 341 → 484，这条断言如期变红，于是就地翻成"应当报出"。
    k14 = {"conclusion": "甲的行为构成以危险方法危害公共安全罪。",
           "cited_ids": ["crim_14"]}
    ck("未支撑罪名：同条非首罪名现在**认得出来**了（原盲区已修）",
       "以危险方法危害公共安全罪" in verify.unbacked_charges(k14, vocab, charge_of))

    # 反向也要对：引了第 114 条再说「决水罪」，读者在该条正文里核对得到，
    # **不该**报未支撑。只认 charge 字段的年代，这条会被误报（charge 是「放火罪」）。
    ck("未支撑罪名：引 114 条说「决水罪」算有支撑（不误报）",
       not verify.unbacked_charges(
           {"conclusion": "甲的行为构成决水罪。", "cited_ids": ["crim_114"]},
           vocab, charge_of))

    ck("未支撑罪名：词表已覆盖同条的全部罪名",
       len(vocab) >= 480, f"{len(vocab)} 个罪名")


def main() -> int:
    print("=" * 64)
    print("刑事模式离线自检（不依赖 Ollama）")
    print("=" * 64)

    m = modes.get("criminal")
    ck("刑事提示词文件存在", m.prompt_file.exists(), str(m.prompt_file.name))
    ck("刑事 Schema 文件存在", m.schema_file.exists(), str(m.schema_file.name))
    ck("刑事法条库文件存在", m.norms_file.exists(), str(m.norms_file.name))

    big, small = modes.get("criminal"), modes.get("civil")
    # 民事门槛必须跟着 config 走 —— 这条守的是"做刑事的活儿时别顺手把民事调参改坏"。
    # 原先硬编码 8.0，民法典全量入库后重标定为 40.0；改成比对 config，
    # 这样以后再标定只改一处，而"刑事代码不碰民事 tuning"这个意图照样守住。
    ck("民事门槛取自 config，未被刑事模式覆盖",
       small.tuning.min_relevance == config.MIN_RELEVANCE_SCORE,
       f"{small.tuning.min_relevance} vs config {config.MIN_RELEVANCE_SCORE}")
    # 原先这里断言「刑事门槛 > 民事门槛」，后来放宽成 `!=`。**两种写法都不够**：
    # `!=` 在两种情况下会误导 ——
    #   · 两库标定后恰好撞成同一个数（完全可能，也该允许）→ 无端报红；
    #   · 谁真去改标定，只要改完两个数仍不相等，它就一声不吭。
    # 真正要守的是"**每个门槛都等于它自己那份标定结论**"，而不是两个数的大小关系
    # （民事 1271 条 / 刑事 506 条，BM25 标尺随语料变，跨库比绝对分是拿苹果比橘子）。
    # 所以改成各自钉常量：**动门槛就必须动这一行**，改动被逼着显形。
    #
    # ⚠️ 民事钉的是 config.CALIBRATED_MIN_RELEVANCE，**不是** config.MIN_RELEVANCE_SCORE
    #    —— 后者可被 LEGAL_MIN_RELEVANCE_SCORE 环境变量覆盖，钉它等于让
    #    "设个环境变量"就能把断言悄悄调绿。
    ck("民事门槛等于 config 的标定常量",
       small.tuning.min_relevance == config.CALIBRATED_MIN_RELEVANCE,
       f"{small.tuning.min_relevance} vs 标定 {config.CALIBRATED_MIN_RELEVANCE}")
    ck("刑事门槛等于自己的标定常量 26.5",
       big.tuning.min_relevance == 26.5,
       f"{big.tuning.min_relevance}")

    r = _retr()
    civil = Retriever(small.norms_file, tuning=small.tuning)
    test_library(r)
    test_retrieval(r)
    test_related_norms(r)
    test_relevance_gate(r)
    test_threshold_margins(r)
    test_verify(r)
    test_unbacked_charge(r)
    test_derive_charge(r)
    test_render(r)
    test_mode_detect(civil, r)

    print("-" * 64)
    if _failures:
        print(f"{FAIL} 失败 {len(_failures)} 项：{_failures}")
        return 1
    print(f"{PASS} 全部通过")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
