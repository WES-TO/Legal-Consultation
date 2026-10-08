"""主流程：检索 → 规则矛盾分析 → 单次 LLM → 校验 → 渲染 → 落盘。

整条链路只有一次模型推理，其余全是确定性代码。
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from . import config, limitation as limitation_mod, llm, render, rules as rules_mod, verify
from .norms import Norm, Retriever


@dataclass
class Result:
    markdown: str
    analysis: dict
    meta: dict
    verdict: verify.Verdict
    hits: list[Norm]
    rule_result: rules_mod.RuleResult
    limitation: limitation_mod.Limitation | None = None
    doc_note: str = ""          # 长文档截断提示（空 = 未截断 / 非文档模式）


def derive_charge(analysis: dict, hits: list[Norm]) -> str:
    """由要件判定推出确定罪名，**不让模型填**。

    为什么不让模型填：实测同一案例、同一提示词，模型填 charge 的概率
    在 1/5 ~ 3/5 之间跳（车库案 1/5、盗窃案 3/5），而它给出的要件判定
    却是 5/5 稳定的。结论既然能从稳定的那部分推出来，就不该交给会抖的那一步。
    （原先提示词里写了「有 unclear 但没有 no 也要填 charge」，实测未被采纳：
      盗窃案主体 unclear×5 时仍填了 3 次，说明模型真正的规则是
      「主观方面必须 yes」。与其继续调提示词，不如把推导搬到代码里。）

    规则：某条文只要没有任何要件判成 no，就够格；够格的带罪名条文
    唯一时认定该罪名，多个（竞合）或出现 no 时不认定，交给 possible_charges。
    这样报告里的「初步认定」与上面那张要件表永远自洽。
    """
    by_norm: dict[str, dict[str, str]] = {}
    for e in analysis.get("elements") or []:
        nid = e.get("norm_id")
        if nid:
            by_norm.setdefault(nid, {})[e.get("element")] = e.get("met")

    chargeable: list[str] = []
    for nid, mets in by_norm.items():
        norm = next((n for n in hits if n.id == nid), None)
        if norm is None or not verify.is_charge_name(norm):
            continue          # 意外事件、正当防卫、过失犯罪这类带【】但不是罪名，跳过
        if any(m == "no" for m in mets.values()):
            continue          # 有要件不成立 → 本罪不成立
        chargeable.append(norm.charge)

    uniq = list(dict.fromkeys(chargeable))      # 去重保序
    return uniq[0] if len(uniq) == 1 else ""


def derive_verdicts(analysis: dict, hits: list[Norm]) -> dict[str, str]:
    """由要件表推出每条被引条文的成立/不成立/存疑，**不让模型碰**。

    这是民事侧的 `derive_charge`。动机与它完全一样 —— 结论该从稳定的那部分
    推出来，不该交给会抖的那一步；区别只是民事没有罪名可推，推的是
    "该条文的法律效果成不成立"。

    实测动机（2026-09-24，n11 赠与案）：模型在要件表里把《民法典》663 条
    的三项要件**全部判为 ❌ no**，结论却写「甲有撤销赠与的权利，可以要求
    乙返还」。要件判定是 5/5 稳定的那一步，所以把它单独渲染出来，
    让"要件说不行、结论说行"在报告里一眼可见 —— 模型可以写反，
    但它没法再让读者看不出它写反了。

    规则（与 derive_charge 同构）：
      有任一要件 no      → 不成立
      无 no 但有 unclear → 存疑（是"用户没说"，不等于"不成立"）
      全部 yes           → 成立

    判定一律按模型的**原始判定**算，不做照抄降级 —— 照抄只在渲染时加一句
    提示（见 verify.undecomposed_norms）。第一版让照抄参与判定，结果凡是
    模型偷懒没拆解要件的案子一律变成"存疑"，连带把答对的也拦了（n05）。
    """
    known = {n.id for n in hits}
    by_norm: dict[str, list[str]] = {}
    for e in analysis.get("elements") or []:
        nid = e.get("norm_id")
        if nid and nid in known:
            by_norm.setdefault(nid, []).append((e.get("met") or "").strip())

    out: dict[str, str] = {}
    for nid, mets in by_norm.items():
        if not mets:
            continue
        if any(m == "no" for m in mets):
            out[nid] = "不成立"
        elif any(m == "unclear" for m in mets):
            out[nid] = "存疑"
        else:
            out[nid] = "成立"
    return out


def analyse(
    query: str,
    retriever: Retriever,
    *,
    model: str | None = None,
    mode=None,
    seed: int | None = None,
    document: bool = False,
    user: str | None = None,
) -> Result:
    query = (query or "").strip()
    if not query:
        raise ValueError("咨询内容为空。")

    # 长文档（判决书/合同）与一句话提问走**不同**的检索与上下文策略：
    #   · 检索：分块联合召回（整篇当 query 会被无关词稀释，实测最高分
    #     反而被"借款/贷款"这类高频词带偏到错误的法条上去）；
    #   · 上下文：正文按 DOC_MAX_CHARS 截断，并把截断这件事写进报告。
    doc_note = ""
    if document:
        original_len = len(query)
        if original_len > config.DOC_MAX_CHARS:
            query = query[:config.DOC_MAX_CHARS]
            doc_note = (
                f"原文 {original_len} 字，超出模型上下文预算，"
                f"已截断为前 {config.DOC_MAX_CHARS} 字送模型分析。"
                f"**后半部分未被阅读**，如需覆盖请分段提交。"
            )

    # 1) 检索法条：模型只能在这些编号里选
    hits = (retriever.search_document(query) if document
            else retriever.search(query))
    if not hits:
        # 区分"没覆盖"和"没匹配上"，并把实测分数告诉用户，
        # 否则只会得到一句让人摸不着头脑的"请扩充法条库"。
        top = getattr(retriever, "last_top_score", 0.0)
        thr = retriever.tuning.min_relevance
        areas = "、".join(sorted({n.short for n in retriever.norms}))
        label = getattr(mode, "label", "民事")
        hint = (
            "   要扩展：往 data/norms/criminal.jsonl 加条文（每行一条 JSON）"
            if getattr(mode, "kind", "civil") == "criminal"
            else "   要扩展：往 data/norms/articles.jsonl 加条文（每行一条 JSON）"
        )
        raise RuntimeError(
            f"本系统的法条库未覆盖这个问题，因此拒绝作答。\n"
            f"   最高检索分 {top:.1f}，低于{label}相关性门槛 {thr:.1f}\n"
            f"   当前收录：{areas}（共 {len(retriever.norms)} 条）\n"
            f"{hint}\n"
            f"   查召回：scripts\\run.bat -Search \"你的问题\"  （不调模型，秒回）\n"
            f"   确属该领域却被拒：调低 LEGAL_MIN_RELEVANCE_SCORE"
        )
    allowed = {n.id for n in hits}
    # 本次检索到的条文中自带的罪名（刑法原文的【罪名】标记）。
    # charge 是自由字符串、没有 norm_id，只能靠这个白名单校验。
    allowed_charges = {n.charge for n in hits if verify.is_charge_name(n)}
    # 库里全部罪名的词表（不止本次命中的）—— 用于检查"结论点名的罪名
    # 在报告里有没有条文支撑"。要全库词表，才认得出结论里冒出的任何罪名。
    #
    # ⚠️ 识别与支撑用**两个不同**的函数，别合并：
    #    · 识别要宽 —— 用 `mentioned_charges()`，正文里出现过的罪名都算，
    #      才认得出结论里冒出的任何写法（341 → 484 个，修掉 k14 的漏报）；
    #    · 支撑要严 —— 用 `charge_names()`，只认条文**自身**的罪名，
    #      不认中段援引的（第 238 条中段写着【故意杀人罪】，但那是叫你去
    #      看第 232 条，不是本条的依据）。取宽会让 k04 那种报告蒙混过关。
    crime_vocab: set[str] = set()
    for n in retriever.norms:
        crime_vocab |= verify.mentioned_charges(n)
    # 本次命中条文的 id → 该条**自身**的罪名，用于判断"被引用的条文算不算支撑"
    charges_of = {n.id: verify.charge_names(n) for n in hits}
    norms_block = retriever.block(hits)

    # 2) LLM 调用：拆事实 + 选条 + 拆要件 + 判要件 + 提争点。
    #    截断（模型写满 num_predict 却没结束 JSON）会**重试一次**：
    #    实测同一问题约一半轮次会失控，重试把成功率从 ~50% 拉到 ~75%，
    #    且只在真失败时多花一次调用。详见 llm.TruncatedError 的说明。
    call = dict(
        query=query, norms_block=norms_block, model=model,
        prompt_file=getattr(mode, "prompt_file", None),
        schema_file=getattr(mode, "schema_file", None),
        seed=seed,
        # 只有云端会用它（换算成匿名 user_id）；本地路径完全不看。
        # CLI 不传 → None → 不发这个字段。
        user=user,
    )
    retried = False
    try:
        analysis, meta = llm.chat_json(**call)
    except llm.TruncatedError:
        # seed 对带 format 的调用不生效（见 config.SEED 的说明），所以这一轮
        # 拿到的是新采样，不是上次那份被截断的输出。
        analysis, meta = llm.chat_json(**call)
        retried = True
    if retried:
        meta = dict(meta, retried=True)

    # 3) 规则引擎独立跑矛盾（零成本，且与模型互为交叉验证）
    facts_for_rules = [
        {
            "id": f.get("id"),
            "text": f.get("text"),
            "aspect": f.get("aspect"),
            "evidence": None,
            "asserted_by": "咨询人",
        }
        for f in (analysis.get("facts") or [])
    ]
    rule_res = rules_mod.analyse(facts_for_rules)

    # 3.5) 诉讼时效：**由代码算，不由模型算**。
    #      实测模型会把「去年3月借款」判成"已超过三年诉讼时效"（实际才一年多）——
    #      日期间隔的算术不该交给语言模型。这一层纯规则 + 日历算术，
    #      与模型完全独立，正是"通用大模型答错、本系统答对"的那个场景。
    #      只用**用户原话**做输入（不用模型抽的 facts）：既保证可复现，
    #      也避免模型改写日期后再算错一次。
    #
    #      ⚠️ **只对民事模式算。** 刑事那边是「追诉时效」，依据是《刑法》87~89 条，
    #         起算点、期间长度、中断规则全都不一样 —— 拿民事诉讼时效的口径去算
    #         追诉时效是错的。刑事追诉时效尚未实现，宁可不给，也不能给错。
    lim_res = (limitation_mod.analyse(query)
               if getattr(mode, "kind", "civil") == "civil" else None)

    # 4) 条文编号归一化。模型会把 `civil_972` 写成 `972`，不归一化就会被判成
    #    编造、再被 sanitize 剔掉，最后以 NO_NORM 拦下整份报告 —— 现场看着
    #    像"模型不会答"，其实只是格式问题（2026-09-24，n21 合伙分利案）。
    #    **必须在 derive_charge 之前**：后者用 `n.id == nid` 查表，
    #    非规范 id 会让它静默跳过该条文，罪名就凭空丢了。
    analysis = verify.normalize_ids(analysis, allowed)

    # 5) 确定罪名一律由要件表推导，**丢弃模型自己填的那个**。
    #    实测模型填 charge 的稳定性只有 1/5~3/5，而要件判定是 5/5 稳定；
    #    结论该从稳定的部分推出来，不该跟着采样抖。
    analysis = dict(analysis, charge=derive_charge(analysis, hits))

    # 6) 民事侧同理：由要件表推出每条条文的成立/不成立/存疑。模型碰不到，
    #    渲染时单独成段 —— 用来把"结论与要件表打架"暴露在明面上。
    analysis = dict(analysis, verdicts=derive_verdicts(analysis, hits))

    # 7) 备选罪名等自由文本仍要对齐到条文自带的规范写法，再交给闸门
    analysis = verify.normalize_charge(analysis, allowed_charges)

    # 8) 校验闸门：不过就剔掉越界引用重算，仍不过则降级（不硬编结论）
    banned = getattr(mode, "banned_phrases", None)
    verdict = verify.verify(analysis, allowed, banned=banned,
                            allowed_charges=allowed_charges,
                            crime_vocab=crime_vocab, charges_of=charges_of,
                            hits=hits)
    if not verdict.passed:
        analysis = verify.sanitize(analysis, allowed, allowed_charges)
        # sanitize 剔掉了越界要件，派生结论必须跟着重算 —— 否则会留下一段
        # 引用了已被删除要件的"要件结论"，那正是本模块要消灭的自相矛盾
        analysis = dict(analysis, verdicts=derive_verdicts(analysis, hits))
        verdict = verify.verify(analysis, allowed, banned=banned,
                                allowed_charges=allowed_charges,
                                crime_vocab=crime_vocab, charges_of=charges_of,
                                hits=hits)
        if not verdict.passed:
            analysis = dict(analysis, conclusion="")

    # 9) 渲染：只渲染真正通过校验的法条
    cited = [n for n in hits if n.id in set(analysis.get("cited_ids") or [])]
    md = render.render(
        query, analysis, cited, rule_res, meta,
        verdict_note=verdict.summary, mode=mode, limitation=lim_res,
        doc_note=doc_note,
    )

    return Result(
        markdown=md,
        analysis=analysis,
        meta=meta,
        verdict=verdict,
        hits=hits,
        rule_result=rule_res,
        limitation=lim_res,
        doc_note=doc_note,
    )


def fingerprint(query: str, model: str, norms_version: str = "") -> str:
    raw = f"{query.strip()}|{model}|{norms_version}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


def save(result: Result, query: str, *, stem: str | None = None, mode=None,
         user: str | None = None) -> Path:
    """落盘报告正文 + 追加一条审计记录。

    ★ `user` 是**报告归属**，由网关从口令解出来、经 api.py 传进来（另见
      `api.py` 的 `AnalyseRequest.user`）。**只有真有值时才写进审计** ——
      "没有 user 字段"与"user 为空串"必须区分得开：前者是 CLI / 脚本产出的、
      或改造之前的旧记录，网关按"无归属"处理；后者会变成一个谁都对不上的名字。
      这也是 `mvp/cli.py` 一行都不用改的原因。
    """
    ts = datetime.now().strftime("%Y%m%d-%H%M%S")
    p = config.OUT / f"{stem or ts}.md"
    p.write_text(result.markdown, encoding="utf-8")

    # 审计（append-only，文件系统即审计库）
    rec = {
        "ts": datetime.now().isoformat(timespec="seconds"),
        "query": query,
        "mode": getattr(mode, "key", None),
        "model": result.meta.get("model"),
        "retrieved": [n.id for n in result.hits],
        "cited_ids": result.analysis.get("cited_ids"),
        "confidence": result.analysis.get("confidence"),
        "contradictions": len(result.rule_result.contradictions),
        "passed": result.verdict.passed,
        "violations": result.verdict.violations,
        "elapsed_s": result.meta.get("elapsed_s"),
        "tok_per_s": result.meta.get("tok_per_s"),
        # seed 是复现一次的钥匙，必须和结论记在一起
        "seed": result.meta.get("seed"),
        # 是否因截断重试过 —— 攒起来才知道这个故障到底多频繁
        "retried": result.meta.get("retried", False),
        "report": p.name,
    }
    # 归属：**只在有值时写**（见 docstring）。别写成 rec["user"] = user ——
    # 那会让每条 CLI 报告都带一个 null，网关的"无归属"判定就得跟着改。
    if user:
        rec["user"] = user

    # 云侧计费 / 配额的数据源（《方案》§9.3③）。
    # ★ **本地也写同名字段**：名字一致，以后做用量报表才不用分两套读法；
    #   本地那两个值就是原来的 prompt_eval_count / eval_count。
    _m = result.meta
    rec["provider"] = _m.get("provider") or "ollama"
    rec["prompt_tokens"] = _m.get("prompt_tokens", _m.get("prompt_eval_count"))
    rec["completion_tokens"] = _m.get("completion_tokens", _m.get("eval_count"))
    for _k in ("reasoning_tokens", "cache_hit_tokens", "cache_miss_tokens"):
        if _m.get(_k) is not None:
            rec[_k] = _m[_k]
    # 降级时记下"你选的是哪个"：`model` 永远记**实际用的**那个，
    # 只有这两个字段对不上时，才看得出这一条报告不是按用户选的模型跑的。
    if _m.get("requested_model") and _m["requested_model"] != _m.get("model"):
        rec["requested_model"] = _m["requested_model"]
    if _m.get("degraded"):
        rec["degraded"] = _m["degraded"]
    # 刑事特有：记下初步罪名，便于事后抽查定性是否离谱
    if result.analysis.get("charge"):
        rec["charge"] = result.analysis["charge"]

    # 诉讼时效：把**代码算出来的**结果记进审计，便于事后核对
    # "模型说的"和"代码算的"是否打架 —— 那正是这一层存在的意义。
    lim = result.limitation
    if lim is not None and lim.triggered():
        rec["limitation"] = {
            "start": lim.start.isoformat() if lim.start else None,
            "due": lim.due.isoformat() if lim.due else None,
            "expired": lim.expired,
            "remaining_days": lim.remaining_days,
            "interrupted": bool(lim.interruptions),
            "basis": lim.basis_ids,
        }
    try:
        with config.AUDIT_FILE.open("a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    except OSError as e:  # 审计失败不应让主流程崩掉
        print(f"[warn] 审计日志写入失败：{e}")
    return p
