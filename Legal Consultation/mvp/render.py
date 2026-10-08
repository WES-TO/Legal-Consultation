"""把模型输出的「判断字段」渲染成三段论 Markdown 报告。

报告由代码写，不由模型写 —— 这是速度的关键，也是格式稳定的关键。
"""
from __future__ import annotations

from datetime import datetime

from . import config, verify
from .norms import Norm
from .rules import RuleResult

MET_ICON = {"yes": "✅ 满足", "no": "❌ 不满足", "unclear": "⚠️ 存疑"}


def _cell(text) -> str:
    """表格单元格转义：换行和竖线会撕碎 Markdown 表格。"""
    return str(text or "").replace("|", "\\|").replace("\n", " ").strip()


def _header(meta: dict) -> str:
    ts = datetime.now().strftime("%Y-%m-%d %H:%M")
    header = (
        f"\n> 生成时间：{ts}　|　模型：`{meta.get('model', '—')}`　|　"
        f"耗时：{meta.get('elapsed_s', '—')}s"
    )
    # ★ 思考档必须标出来。
    #   两个档的**上游模型名是一样的**（都叫 deepseek-v4-pro），
    #   而实测差了 4 倍以上（同一句话：非思考 8.9s / 思考 38.4s，
    #   思考那次烧了 2407 个推理 token）。不标的话，读报告的人
    #   看到一个慢得离谱的耗时，**根本无从得知原因**；
    #   而推理 token 同样计费，费用差也在这一行里。
    if meta.get("thinking"):
        header += "　|　🧠 思考档"
    if meta.get("tok_per_s"):
        header += f"　|　{meta['tok_per_s']} tok/s"
    if meta.get("cached"):
        header += "　|　⚡ 缓存命中"

    # ★ 降级必须写进报告本身，不能只写在日志里（《方案》§8.2④）。
    #
    #   为什么放在**报告头**而不是文末：读报告的人可能在微信里只看到截图的上半部分，
    #   也可能只复制了前几段。放在头部意味着"只要读了这份报告，就一定看到它变了"。
    #   这与"截断必须写进报告"是同一条原则 —— 静默换模型比不换更糟：
    #   用户以为拿到的是云端强模型的结论，实际是 7b 的，而两者在"答反"上差得很远。
    degraded = meta.get("degraded")
    if degraded:
        header += (
            f"\n>\n> ⚠️ **已降级**：本次请求的 `{degraded.get('from', '—')}` 没有跑成"
            f"（{degraded.get('reason', '原因未记录')}），"
            f"报告实际由 `{meta.get('model', '—')}`（{meta.get('provider', '本地')}）生成。"
            "**结论请按该模型的能力理解，不要按你选的那一档理解。**"
        )
    return header


def render(
    query: str,
    analysis: dict,
    cited: list[Norm],
    rules: RuleResult,
    meta: dict,
    *,
    verdict_note: str | None = None,
    mode=None,
    limitation=None,
    doc_note: str = "",
) -> str:
    """按模式分派。mode 为空时按民事处理，保证既有调用点行为不变。

    ⚠️ 新增模式**必须在这里登记**，否则会静默落到 `render_civil` ——
    生成一份标题写着"法律咨询意见"、结构是民事六节的报告。
    程序模式刚接上时就踩过这个：检索明明走的刑诉法库，
    报告却按"大前提—小前提—要件涵摄"排，节标题全不对。
    """
    kind = getattr(mode, "kind", "civil") if mode is not None else "civil"
    if kind == "criminal":
        return render_criminal(
            query, analysis, cited, rules, meta,
            verdict_note=verdict_note, mode=mode, doc_note=doc_note,
        )
    if kind == "procedure":
        return render_procedure(
            query, analysis, cited, rules, meta,
            verdict_note=verdict_note, mode=mode, doc_note=doc_note,
        )
    return render_civil(query, analysis, cited, rules, meta,
                        verdict_note=verdict_note, limitation=limitation,
                        doc_note=doc_note)


def _doc_note_block(doc_note: str) -> list[str]:
    """长文档被截断时的醒目提示。空字符串则不产生任何内容。

    ⚠️ 这一块**必须显眼**。悄悄截断会让用户以为模型读完了全文，
    于是把"报告里没提到某个事实"理解成"那个事实不重要"——
    而实际上它压根没进模型。这是长文模式最容易骗到人的地方。
    """
    if not doc_note:
        return []
    return ["", f"> ⚠️ **输入被截断**：{doc_note}", ""]


def _no_conclusion_note(verdict_note: str | None) -> str:
    """闸门拦下结论时显示什么。

    原先是写死的一句「因**引用条目**未通过校验」—— 那是按"引用越界"这一种
    失败写的。2026-09-23 加了 UNBACKED_CHARGE（引用**没问题**，是结论点名的
    罪名没有条文支撑）之后，写死那句会把用户引到错误的方向去排查。
    改成显示闸门给出的真实原因。
    """
    reason = (verdict_note or "").replace("⚠️", "").strip()
    if not reason or reason.startswith("✅"):
        return "_系统未给出结论，且未记录原因（异常情况，请查看 logs/audit.jsonl）。_\n"
    return ("_闸门未通过，系统不给出结论。_\n\n"
            f"> 原因：{reason}\n"
            ">\n"
            "> 上面的要件表与法条仍然有效，可据此人工核查。\n")


VERDICT_ICON = {"成立": "✅", "不成立": "❌", "存疑": "⚠️"}


def _derived_verdicts(analysis: dict, cited: list[Norm]) -> list[str]:
    """「要件结论」段：每条被引条文的成立 / 不成立 / 存疑，由要件表推导。

    **不由模型写** —— 与刑事侧的 derive_charge 同源（见 analyse.derive_verdicts）。
    单独成段是为了让"要件说不行、结论说行"一眼可见：模型可以写反，
    但它没法再让读者看不出它写反了。

    实测动机（2026-09-24，n11 赠与案）：要件表里 663 条的三项要件全判 ❌，
    结论却写「甲有撤销赠与的权利，可以要求乙返还」。
    """
    vs = analysis.get("verdicts") or {}
    rows = [(n, vs[n.id]) for n in cited if n.id in vs]
    if not rows:
        return []

    und = verify.undecomposed_norms(analysis, cited)
    out = ["", "**要件结论**（由上面的要件表推导，非模型生成）", ""]
    for n, v in rows:
        # 说明"为什么是存疑"：要件列是照抄条文原文时，判定被降级了。
        # 不写这一句，读者会以为只是事实没说清，而不是模型没做拆解。
        note = "　_（注：要件系照抄条文原文，未真正拆解，该判定依据不足）_" if n.id in und else ""
        out.append(f"- {n.cite()} → **{v}** {VERDICT_ICON.get(v, '')}{note}")

    if any(v == "不成立" for _, v in rows):
        out.append("")
        out.append(
            "> ⚠️ 上表中有条文的要件被判为**不满足**，即该条的法律效果不能成立。"
            "下面的结论若与这一判断相悖，以要件表为准。"
        )
    return out


def _limitation_block(lim) -> list[str]:
    """「诉讼时效计算」段：**由代码算，非模型生成**。

    单独成段是刻意的 —— 这是本系统对通用大模型最直观的一个胜出点：
    模型会把「去年3月借款」算成"已超过三年诉讼时效"，而这里是日历算术，
    算出来是"还有 615 天"。把两者并排放进同一份报告，
    "模型可以写错、但它没法让读者看不出它写错了"。

    没有算出东西（用户没问时效 / 没有可用日期）就整段不出现 ——
    每份报告都挂一段"未能计算"只会稀释真正重要的信息。
    """
    if lim is None:
        return []

    # 不适用诉讼时效（196 条）：这种情况下算多少都是误导，只说明不适用
    if lim.excluded:
        return [
            "", "**诉讼时效计算**（由代码计算，非模型生成）", "",
            f"> 本案请求权属于《民法典》196 条规定**不适用诉讼时效**的情形"
            f"（命中：{'、'.join(lim.excluded)}），因此不发生「过期」问题。",
        ]

    if not lim.triggered():
        return []

    rows = [
        ("基础日期", f"{lim.anchor.isoformat()}（原文「{lim.anchor_raw}」）"),
        ("约定履行期", lim.period_raw or "—（未识别到）"),
        ("起算日", lim.start.isoformat()),
        ("时效期间", f"{3} 年（《民法典》188 条）"),
        ("届满日", lim.due.isoformat()),
        ("距今", f"尚有 **{lim.remaining_days} 天**" if not lim.expired
                 else f"已过 **{abs(lim.remaining_days)} 天**"),
        ("是否已过", "**未过诉讼时效** ✅" if not lim.expired else "**已过诉讼时效** ⚠️"),
    ]

    out = ["", "**诉讼时效计算**（由代码计算，非模型生成）", ""]
    out.append("| 项目 | 结果 |")
    out.append("|---|---|")
    for k, v in rows:
        out.append(f"| {_cell(k)} | {_cell(v)} |")

    basis = "、".join(f"《民法典》{b.split('_')[1]} 条" if b.startswith("civil_") else b
                      for b in lim.basis_ids)
    if basis:
        out.append("")
        out.append(f"依据：{basis}")

    if lim.interruptions:
        out.append("")
        out.append(f"- 中断事由（195 条）：{'；'.join(lim.interruptions)}")
    if lim.suspensions:
        out.append(f"- 中止事由（194 条）：{'；'.join(lim.suspensions)}")

    for w in lim.warnings:
        out.append("")
        out.append(f"> ⚠️ {w}")

    out.append("")
    out.append("> 本段由**规则与日历计算**得出，与上方模型输出的结论相互独立。"
               "两者不一致时，**以本段为准** —— 日期间隔是算术问题，不是法律判断问题。")
    return out


def render_civil(
    query: str,
    analysis: dict,
    cited: list[Norm],
    rules: RuleResult,
    meta: dict,
    *,
    verdict_note: str | None = None,
    limitation=None,
    doc_note: str = "",
) -> str:
    L: list[str] = []
    header = _header(meta)

    L.append("# 法律咨询意见")
    L.append(header)
    L.append("\n---\n")

    # ---------- 零、咨询原话 ----------
    L.append("## 〇、咨询内容\n")
    L.append("> " + (query or "").replace("\n", "\n> "))
    L.append("")
    L.extend(_doc_note_block(doc_note))

    # ---------- 一、大前提 ----------
    L.append("\n## 一、大前提：法律法规\n")
    L.append("> 以下条文由系统从法条库检索并**原文引用，非模型生成**。\n")
    if cited:
        for n in cited:
            L.append(f"**{n.cite()}**　`{n.id}`")
            L.append(f"\n> {n.text}\n")
    else:
        L.append("_未检索到直接适用的法律条文。_\n")

    # ---------- 二、小前提 ----------
    L.append("\n## 二、小前提：案件事实\n")
    facts = analysis.get("facts") or []
    if facts:
        L.append("| 编号 | 事实 | 类型 |")
        L.append("|---|---|---|")
        for f in facts:
            L.append(
                f"| {_cell(f.get('id'))} | {_cell(f.get('text'))} | {_cell(f.get('aspect'))} |"
            )
    else:
        L.append("_未能提取出结构化事实，请补充描述。_")

    # ---------- 三、要件涵摄 ----------
    L.append("\n## 三、要件涵摄（大前提 × 小前提）\n")
    els = analysis.get("elements") or []
    if els:
        L.append("| 法条 | 构成要件 | 是否满足 | 依据事实 | 说明 |")
        L.append("|---|---|---|---|---|")
        for e in els:
            n = next((x for x in cited if x.id == e.get("norm_id")), None)
            cite = n.cite() if n else (e.get("norm_id") or "")
            fr = "、".join(e.get("facts") or []) or "—"
            met = e.get("met", "")
            L.append(
                f"| {_cell(cite)} | {_cell(e.get('element'))} | "
                f"{MET_ICON.get(met, _cell(met))} | {_cell(fr)} | {_cell(e.get('why'))} |"
            )
    else:
        L.append("_未拆解出构成要件。_")

    L.extend(_derived_verdicts(analysis, cited))
    L.extend(_limitation_block(limitation))

    # ---------- 四、争议与矛盾 ----------
    L.append("\n## 四、案件争议与矛盾分析\n")
    issues = analysis.get("issues") or []
    if issues:
        L.append("### （一）争议焦点\n")
        for i, it in enumerate(issues, 1):
            L.append(f"{i}. **{it.get('question', '')}**")
            if it.get("side_a"):
                L.append(f"   - 一方主张：{it['side_a']}")
            if it.get("side_b"):
                L.append(f"   - 另一方主张：{it['side_b']}")
        L.append("")

    L.append("### （二）矛盾清单\n")
    if rules.contradictions:
        L.append("| 类型 | 内容 | 严重度 | 来源 |")
        L.append("|---|---|---|---|")
        for c in rules.contradictions:
            flag = " ⚠️" if c.must_disclose() else ""
            L.append(
                f"| {_cell(c.kind)} | {_cell(c.detail)} | {c.severity:.2f}{flag} | {_cell(c.source)} |"
            )
    else:
        L.append("_规则引擎未检出显性矛盾。这不代表不存在，仍需人工核查。_")

    if rules.to_prove:
        L.append("\n### （三）待证事实\n")
        L.append("以下事实目前缺乏证据支撑，是本案的举证重点：\n")
        for t in rules.to_prove:
            L.append(f"- {t}")

    # ---------- 五、结论 ----------
    L.append("\n## 五、结论：案件裁判事由\n")
    conclusion = (analysis.get("conclusion") or "").strip()
    if conclusion:
        L.append(f"**{conclusion}**\n")
    else:
        L.append(_no_conclusion_note(verdict_note))
    if analysis.get("if_not"):
        L.append(f"\n**条件分支**：{analysis['if_not']}\n")
    if conclusion:
        L.append(f"\n**判断把握**：{analysis.get('confidence', '—')}\n")
    else:
        # 结论都没给出，谈"把握"没有意义。原先这里照样打印，于是同一节里
        # 上面写「系统不给出结论」、下面写「判断把握：高」，自相矛盾
        # （实测 k03 就是这样）。撤回来，并说明是撤回而非遗漏。
        L.append("\n**判断把握**：已撤回（结论未通过校验，不评价把握）\n")

    # ---------- 六、需补充的信息 ----------
    need = analysis.get("need_to_ask") or []
    L.append("\n## 六、需要您补充的信息\n")
    if need:
        for i, q in enumerate(need, 1):
            L.append(f"{i}. {q}")
    else:
        L.append("_暂无需补充。_")

    # ---------- 校验与免责 ----------
    L.append("\n---\n")
    if verdict_note:
        L.append(f"> 🔒 **校验闸门**：{verdict_note}\n")
    L.append(f"> ⚠️ **免责声明**：{config.DISCLAIMER}\n")

    return "\n".join(L)


# ---------------------------------------------------------------------------
# 刑事：四要件
# ---------------------------------------------------------------------------
def render_criminal(
    query: str,
    analysis: dict,
    cited: list[Norm],
    rules: RuleResult,
    meta: dict,
    *,
    verdict_note: str | None = None,
    mode=None,
    doc_note: str = "",
) -> str:
    """刑事报告。结构与民事不同：四要件 + 罪名认定 + 量刑情节。

    同样坚持「报告由代码写，不由模型写」——模型只填判断字段。
    """
    disclaimer = getattr(mode, "disclaimer", None) or config.DISCLAIMER
    title = getattr(mode, "report_title", None) or "# 刑事法律意见"

    L: list[str] = []
    L.append(title)
    L.append(_header(meta))
    L.append("\n---\n")

    # ---------- 〇 咨询内容 ----------
    L.append("## 〇、咨询内容\n")
    L.append("> " + (query or "").replace("\n", "\n> "))
    L.append("")
    L.extend(_doc_note_block(doc_note))

    # ---------- 一 大前提 ----------
    L.append("\n## 一、大前提：刑法条文\n")
    L.append("> 以下条文由系统从法条库检索并**原文引用，非模型生成**。\n")
    if cited:
        for n in cited:
            charge = f"　【{n.charge}】" if getattr(n, "charge", None) else ""
            L.append(f"**{n.cite()}**{charge}　`{n.id}`")
            L.append(f"\n> {n.text}\n")
    else:
        L.append("_未检索到直接适用的刑法条文。_\n")

    # ---------- 二 案件事实 ----------
    L.append("\n## 二、案件事实\n")
    facts = analysis.get("facts") or []
    if facts:
        L.append("| 编号 | 事实 | 类型 |")
        L.append("|---|---|---|")
        for f in facts:
            L.append(
                f"| {_cell(f.get('id'))} | {_cell(f.get('text'))} | {_cell(f.get('aspect'))} |"
            )
    else:
        L.append("_未能提取出结构化事实，请补充描述。_")

    # ---------- 三 四要件分析 ----------
    L.append("\n## 三、四要件分析\n")
    els = analysis.get("elements") or []
    if els:
        L.append("| 法条 | 要件 | 是否成立 | 依据事实 | 说明 |")
        L.append("|---|---|---|---|---|")
        for e in els:
            n = next((x for x in cited if x.id == e.get("norm_id")), None)
            cite = n.cite() if n else (e.get("norm_id") or "")
            fr = "、".join(e.get("facts") or []) or "—"
            met = e.get("met", "")
            L.append(
                f"| {_cell(cite)} | {_cell(e.get('element'))} | "
                f"{MET_ICON.get(met, _cell(met))} | {_cell(fr)} | {_cell(e.get('why'))} |"
            )
        L.append("")
        L.append(
            "> 要件出现**不成立（❌ no）**才否定本罪；标注「存疑」属事实未明，"
            "不据此否定罪名，但需补充核实。"
        )
    else:
        L.append("_未拆解出四要件。_")

    # ---------- 四 罪名认定与竞合 ----------
    L.append("\n## 四、罪名认定与竞合\n")
    charge = (analysis.get("charge") or "").strip()
    if charge:
        L.append(f"**初步认定**：{charge}\n")
    else:
        L.append("_存在不成立的要件，暂不认定确定罪名，以下为可能方向。_\n")

    poss = analysis.get("possible_charges") or []
    if poss:
        L.append("| 可能罪名 | 对应法条 | 理由 |")
        L.append("|---|---|---|")
        for c in poss:
            n = next((x for x in cited if x.id == c.get("norm_id")), None)
            cite = n.cite() if n else (c.get("norm_id") or "—")
            L.append(f"| {_cell(c.get('charge'))} | {_cell(cite)} | {_cell(c.get('reason'))} |")
    else:
        L.append("_未给出备选罪名。_")

    # ---------- 五 量刑情节 ----------
    L.append("\n## 五、量刑情节\n")
    sent = analysis.get("sentencing") or []
    if sent:
        L.append("| 情节 | 方向 | 依据 |")
        L.append("|---|---|---|")
        for s in sent:
            L.append(
                f"| {_cell(s.get('factor'))} | {_cell(s.get('direction'))} | {_cell(s.get('basis'))} |"
            )
    else:
        L.append("_未识别出量刑情节（用户未提及，或无需评价）。_")

    # ---------- 六 争议焦点与矛盾 ----------
    L.append("\n## 六、争议焦点与矛盾分析\n")
    issues = analysis.get("issues") or []
    if issues:
        L.append("### （一）争议焦点\n")
        for i, it in enumerate(issues, 1):
            L.append(f"{i}. **{it.get('question', '')}**")
            if it.get("side_a"):
                L.append(f"   - 控方立场：{it['side_a']}")
            if it.get("side_b"):
                L.append(f"   - 辩方立场：{it['side_b']}")
        L.append("")

    L.append("### （二）事实矛盾\n")
    if rules.contradictions:
        L.append("| 类型 | 内容 | 严重度 | 来源 |")
        L.append("|---|---|---|---|")
        for c in rules.contradictions:
            flag = " ⚠️" if c.must_disclose() else ""
            L.append(
                f"| {_cell(c.kind)} | {_cell(c.detail)} | {c.severity:.2f}{flag} | {_cell(c.source)} |"
            )
    else:
        L.append("_规则引擎未检出显性矛盾。这不代表不存在，仍需人工核查。_")

    if rules.to_prove:
        L.append("\n### （三）待查事实\n")
        L.append("以下事实目前缺乏证据支撑，是本案定性的关键：\n")
        for t in rules.to_prove:
            L.append(f"- {t}")

    # ---------- 七 结论 ----------
    L.append("\n## 七、结论\n")
    conclusion = (analysis.get("conclusion") or "").strip()
    if conclusion:
        L.append(f"**{conclusion}**\n")
    else:
        L.append(_no_conclusion_note(verdict_note))
    if analysis.get("if_not"):
        L.append(f"\n**条件分支**：{analysis['if_not']}\n")
    if conclusion:
        L.append(f"\n**判断把握**：{analysis.get('confidence', '—')}\n")
    else:
        # 结论都没给出，谈"把握"没有意义。原先这里照样打印，于是同一节里
        # 上面写「系统不给出结论」、下面写「判断把握：高」，自相矛盾
        # （实测 k03 就是这样）。撤回来，并说明是撤回而非遗漏。
        L.append("\n**判断把握**：已撤回（结论未通过校验，不评价把握）\n")

    # ---------- 八 需补充的信息 ----------
    need = analysis.get("need_to_ask") or []
    L.append("\n## 八、需要您补充的信息\n")
    if need:
        for i, q in enumerate(need, 1):
            L.append(f"{i}. {q}")
    else:
        L.append("_暂无需补充。_")

    # ---------- 校验与免责 ----------
    L.append("\n---\n")
    if verdict_note:
        L.append(f"> 🔒 **校验闸门**：{verdict_note}\n")
    L.append(f"> ⚠️ **免责声明**：{disclaimer}\n")

    return "\n".join(L)


# ---------------------------------------------------------------------------
# 程序：法定条件 + 阶段 + 期限
# ---------------------------------------------------------------------------
def render_procedure(
    query: str,
    analysis: dict,
    cited: list[Norm],
    rules: RuleResult,
    meta: dict,
    *,
    verdict_note: str | None = None,
    mode=None,
    doc_note: str = "",
) -> str:
    """刑事程序报告。结构与民事/刑事都不同：法定条件 + 程序阶段 + 期限。

    ⚠️ 这一档**不做犯罪构成分析**。用户问「我哥被刑拘了能取保候审吗」，
    要的是"能不能办、找谁办、多长期限"，不是"构成什么罪"——
    套四要件会得出「犯罪主体：✅满足」这种对用户毫无用处的废话。

    同样坚持「报告由代码写，不由模型写」：模型只填判断字段。
    期限也**只抄法条明文**，不让模型推算日期（算日期是代码的活，
    见 mvp/limitation.py；模型算日期实测会错）。
    """
    disclaimer = getattr(mode, "disclaimer", None) or config.DISCLAIMER
    title = getattr(mode, "report_title", None) or "# 刑事诉讼程序意见"

    L: list[str] = []
    L.append(title)
    L.append(_header(meta))
    L.append("\n---\n")

    # ---------- 〇 咨询内容 ----------
    L.append("## 〇、咨询内容\n")
    L.append("> " + (query or "").replace("\n", "\n> "))
    L.append("")
    L.extend(_doc_note_block(doc_note))

    # ---------- 一 大前提 ----------
    L.append("\n## 一、大前提：刑事诉讼法条文\n")
    L.append("> 以下条文由系统从法条库检索并**原文引用，非模型生成**。\n")
    if cited:
        for n in cited:
            L.append(f"**{n.cite()}**　`{n.id}`")
            L.append(f"\n> {n.text}\n")
    else:
        L.append("_未检索到直接适用的程序条文。_\n")

    # ---------- 二 案件事实 ----------
    L.append("\n## 二、案件事实\n")
    facts = analysis.get("facts") or []
    if facts:
        L.append("| 编号 | 事实 | 类型 |")
        L.append("|---|---|---|")
        for f in facts:
            L.append(
                f"| {_cell(f.get('id'))} | {_cell(f.get('text'))} | {_cell(f.get('aspect'))} |"
            )
    else:
        L.append("_未能提取出结构化事实，请补充描述。_")
    L.append("")
    L.append(f"**程序阶段**：{_cell(analysis.get('stage')) or '不确定'}"
             f"　|　**有权机关**：{_cell(analysis.get('authority')) or '需向办案机关确认'}")

    # ---------- 三 法定条件 ----------
    L.append("\n## 三、法定条件分析\n")
    L.append("> 把引用条文的适用条件逐条拆开判定。**这些不是犯罪构成要件**，"
             "而是「能不能适用这一条」的条件。\n")
    els = analysis.get("elements") or []
    if els:
        L.append("| 法条 | 适用条件 | 是否满足 | 依据事实 | 说明 |")
        L.append("|---|---|---|---|---|")
        for e in els:
            n = next((x for x in cited if x.id == e.get("norm_id")), None)
            cite = n.cite() if n else (e.get("norm_id") or "")
            fr = "、".join(e.get("facts") or []) or "—"
            met = e.get("met", "")
            L.append(
                f"| {_cell(cite)} | {_cell(e.get('element'))} | "
                f"{MET_ICON.get(met, _cell(met))} | {_cell(fr)} | {_cell(e.get('why'))} |"
            )
        L.append("")
        L.append("> 条件出现**不成立（❌ no）**才否定该条的适用；"
                 "标注「存疑」属事实未明，**不等于不满足**，需补充核实。")
    else:
        L.append("_未拆解出适用条件。_")

    L.extend(_derived_verdicts(analysis, cited))

    # ---------- 四 期限 ----------
    L.append("\n## 四、相关期限\n")
    dead = analysis.get("deadlines") or []
    if dead:
        L.append("| 事项 | 期限 | 依据 |")
        L.append("|---|---|---|")
        for d in dead:
            L.append(f"| {_cell(d.get('item'))} | {_cell(d.get('period'))} | "
                     f"{_cell(d.get('basis'))} |")
        L.append("")
        L.append("> ⚠️ 上表**只抄法条明文规定的期间**，不是对本案日期的推算。"
                 "具体到本案什么时候届满，要看文书送达日、起算规则与节假日顺延，"
                 "**请以办案机关的通知或律师的计算为准**。")
    else:
        L.append("_引用条文中未含明文期限。_")

    # ---------- 五 争议焦点与矛盾 ----------
    L.append("\n## 五、争议焦点与事实矛盾\n")
    issues = analysis.get("issues") or []
    if issues:
        L.append("### （一）争议焦点\n")
        for i, it in enumerate(issues, 1):
            L.append(f"{i}. **{it.get('question', '')}**")
            if it.get("side_a"):
                L.append(f"   - 一方立场：{it['side_a']}")
            if it.get("side_b"):
                L.append(f"   - 另一方立场：{it['side_b']}")
        L.append("")

    L.append("### （二）事实矛盾\n")
    if rules.contradictions:
        L.append("| 类型 | 内容 | 严重度 | 来源 |")
        L.append("|---|---|---|---|")
        for c in rules.contradictions:
            flag = " ⚠️" if c.must_disclose() else ""
            L.append(
                f"| {_cell(c.kind)} | {_cell(c.detail)} | {c.severity:.2f}{flag} | {_cell(c.source)} |"
            )
    else:
        L.append("_规则引擎未检出显性矛盾。这不代表不存在，仍需人工核查。_")

    if rules.to_prove:
        L.append("\n### （三）待核实事项\n")
        for t in rules.to_prove:
            L.append(f"- {t}")

    # ---------- 六 结论 ----------
    L.append("\n## 六、结论\n")
    conclusion = (analysis.get("conclusion") or "").strip()
    if conclusion:
        L.append(f"**{conclusion}**\n")
    else:
        L.append(_no_conclusion_note(verdict_note))
    if analysis.get("if_not"):
        L.append(f"\n**条件分支**：{analysis['if_not']}\n")
    if conclusion:
        L.append(f"\n**判断把握**：{analysis.get('confidence', '—')}\n")
    else:
        L.append("\n**判断把握**：已撤回（结论未通过校验，不评价把握）\n")

    # ---------- 七 需补充的信息 ----------
    need = analysis.get("need_to_ask") or []
    L.append("\n## 七、需要您补充的信息\n")
    if need:
        for i, q in enumerate(need, 1):
            L.append(f"{i}. {q}")
    else:
        L.append("_暂无需补充。_")

    # ---------- 校验与免责 ----------
    L.append("\n---\n")
    if verdict_note:
        L.append(f"> 🔒 **校验闸门**：{verdict_note}\n")
    L.append(f"> ⚠️ **免责声明**：{disclaimer}\n")

    return "\n".join(L)
