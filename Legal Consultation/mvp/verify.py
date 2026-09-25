"""校验闸门。本地版只保留最关键的几条，但一条都不能少。

第 1 条是红线：模型引用的法条必须来自本次检索结果。
只要这条守住，"大前提"就物理上不可能是编造的——哪怕模型只有 3B。
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from . import config


@dataclass
class Verdict:
    passed: bool
    violations: list[str] = field(default_factory=list)

    @property
    def summary(self) -> str:
        return "✅ 通过" if self.passed else "⚠️ " + "; ".join(self.violations)


# 刑法第二编「分则」自第一百零二条起，之前是总则。分则条文才带罪名。
CRIMINAL_SPECIFIC_PART_START = 102


def is_charge_name(norm) -> bool:
    """判断条文自带的是不是**罪名**。

    三个条件缺一不可：
      1. 是《刑法》的条文 —— 罪名只可能出自刑法。库里的其他法律
         （如《道路交通安全法》第一百一十九条）条号也在 102 以上，
         不加这条会误判；
      2. 条号 >= 102（刑法分则起点，之前是总则）；
      3. 标记以「罪」字结尾。

    ⚠️ 只判断「罪」字会漏掉总则的【故意犯罪】(crim_14) 和【过失犯罪】(crim_15)：
    它们以「罪」结尾，却是**概念不是罪名**。实测这个漏洞让 charge 连续 5 次
    填出「过失犯罪」这种根本不是罪名的东西 —— 而且是靠 tools/consistency.py
    的批量数据发现的，单跑一次很可能就当成「修好了」放过去了。
    """
    if getattr(norm, "short", None) != "刑法":
        return False
    charge = getattr(norm, "charge", None)
    if not charge or not str(charge).strip().endswith("罪"):
        return False
    num = getattr(norm, "num", None)
    return num is not None and num >= CRIMINAL_SPECIFIC_PART_START


def match_charge(raw: str | None, allowed_charges: set[str]) -> str | None:
    """把模型写的罪名对齐到检索条文自带的规范罪名。

    条文里的【罪名】抄自刑法原文，是权威写法；模型则常写得近似
    （「过失致人死亡」少一个「罪」字）。对齐不了返回 None，
    由闸门决定是否拦下 —— 不在这里硬猜。
    """
    s = (raw or "").strip()
    if len(s) < 2 or not allowed_charges:
        return None
    if s in allowed_charges:
        return s
    # 只差一个「罪」字：模型少写或多写
    for cand in (s + "罪", s[:-1] if s.endswith("罪") else s):
        if cand in allowed_charges:
            return cand
    # 包含关系：「过失致人死亡罪（疏忽大意）」vs「过失致人死亡罪」。
    # 必须唯一命中才认，否则宁可不对齐。
    subs = sorted(c for c in allowed_charges if s in c or c in s)
    return subs[0] if len(subs) == 1 else None


def normalize_charge(analysis: dict, allowed_charges: set[str]) -> dict:
    """罪名写法对齐到规范形式，并丢掉名字为空的备选罪名行。

    模型偶尔会在 possible_charges 里塞一个空罪名，渲染出来就是
    「|  | — | 理由… |」这种没有主语的表格行，先剔掉。
    """
    if not allowed_charges:
        return analysis
    out = dict(analysis)

    raw = (out.get("charge") or "").strip()
    if raw:
        # 对不上就原样留着，让闸门去报 UNKNOWN_CHARGE，不要悄悄改成别的罪
        out["charge"] = match_charge(raw, allowed_charges) or raw

    poss = out.get("possible_charges")
    if poss is not None:
        cleaned = []
        for c in poss:
            name = (c.get("charge") or "").strip()
            if not name:
                continue
            c = dict(c)
            c["charge"] = match_charge(name, allowed_charges) or name
            cleaned.append(c)
        out["possible_charges"] = cleaned
    return out


def _digits(s: str) -> str | None:
    """取字符串里第一段连续数字。'civil_972'→'972'，'第972条'→'972'。"""
    m = re.search(r"(\d+)", s or "")
    return m.group(1) if m else None


def canonical_id(raw: str, allowed: set[str]) -> str:
    """把模型写的条文编号归一到**本次检索**的规范 id。

    实测（2026-09-24，n21 合伙分利案）：模型把 `civil_972` 写成 `972`。
    不归一化的话链条是这样的 —— verify 判 FABRICATED_NORM → sanitize 把
    整条引用剔掉 → 报告变成"零引用" → 最后以 NO_NORM 拦下整份报告。
    **现场表现像"模型不会答"，实际只是格式问题。**

    ⚠️ 只在 allowed 集合里解析，**不做全局裸数字映射**：库里存在跨前缀
    重号（'civil_2'/'sppi_2'、'civil_16'/'sppi_16' 等 11 个），裸数字全局
    不唯一；而 allowed 是本次注入的条文，天然就是消歧义的上下文。

    解析不出来就原样返回 —— 让 FABRICATED_NORM 照常报出来，
    不要在归一化这一步把真正的编造悄悄放过去。
    """
    s = (raw or "").strip()
    if not s or s in allowed:
        return s
    d = _digits(s)
    if not d:
        return s
    cands = [a for a in allowed if _digits(a) == d]
    return cands[0] if len(cands) == 1 else s


def normalize_ids(analysis: dict, allowed_ids: set[str]) -> dict:
    """把 cited_ids 与 elements[].norm_id 一并归一化。

    必须在 derive_charge 之前调用：`derive_charge` 用 `n.id == nid` 查表，
    非规范 id 会让它**静默跳过**该条文，罪名就凭空丢了（刑事侧同样受害）。
    """
    out = dict(analysis)
    out["cited_ids"] = [canonical_id(i, allowed_ids)
                        for i in (analysis.get("cited_ids") or [])]
    els = []
    for e in analysis.get("elements") or []:
        e = dict(e)
        if e.get("norm_id"):
            e["norm_id"] = canonical_id(e["norm_id"], allowed_ids)
        els.append(e)
    out["elements"] = els
    return out


COPY_RATIO = 0.6


def _norm_key(text: str) -> str:
    """去掉空白与标点、只留实义字符。用于比对"照抄条文"。"""
    return re.sub(r"[\s\W_]+", "", text or "")


def is_copied_element(element: str, norm) -> bool:
    """判断某个"构成要件"是不是把法条原文整条抄了一遍。

    实测动机（2026-09-24，n11 赠与案，连续两轮都出现）：模型有时不做拆解，
    直接把整条法条原文填进 elements 的 element 字段再打勾 ——

        | 665 | 撤销权人撤销赠与的，可以向受赠人请求返还赠与的财产。 | ✅ 满足 |

    这样的要件表是**空的**："撤销权人撤销赠与的，可以向受赠人请求返还"
    整句判"满足"，没有拆出任何可核对的内容，但报告看起来一切正常。
    这违反本系统"要件涵摄"的核心契约，而且它会让"成立"这个派生结论失真。

    判据：要件本该是从条文里拆出来的**短句**，长度占比很小（实测真要件多在
    0.1 以下）；整条照抄则接近 1。阈值 0.6 取得宽松，宁可放过不要误伤。
    """
    e = _norm_key(element)
    n = _norm_key(getattr(norm, "text", ""))
    return bool(n) and len(e) >= 12 and len(e) / len(n) >= COPY_RATIO


def has_negated(analysis: dict) -> bool:
    """是否有要件被**明确否定**（met == no）。

    这是判定"结论与要件表矛盾"的分界线。注意 unclear 不算 ——
    schema 里 unclear 的语义是"**用户没说**"，不是"不成立"。
    拿 unclear 去拦一个肯定结论是误伤：事实没说清是 need_to_ask 该兜的事，
    不是结论没依据。（2026-09-24 实测踩过：第一版把照抄的要件降级成 unclear
    再参与判定，结果 n05 无因管理案**答对了却被拦下**。）
    """
    return any((e.get("met") or "").strip() == "no"
               for e in (analysis.get("elements") or []))


def _elements_by_norm(analysis: dict, hits) -> dict[str, list[tuple[dict, object]]]:
    """把 elements 按 norm_id 归拢，并带上对应的 Norm 对象（供照抄检查用）。"""
    by_id = {n.id: n for n in (hits or [])}
    out: dict[str, list[tuple[dict, object]]] = {}
    for e in analysis.get("elements") or []:
        nid = e.get("norm_id")
        if nid and nid in by_id:
            out.setdefault(nid, []).append((e, by_id[nid]))
    return out


def undecomposed_norms(analysis: dict, hits) -> set[str]:
    """要件**全部**是照抄条文原文的条文 id —— 即要件没被真正拆解。

    只用于渲染时说明"为什么这条是存疑"，不参与判定（判定见 effective_met）。
    """
    out: set[str] = set()
    for nid, rows in _elements_by_norm(analysis, hits).items():
        if rows and all(is_copied_element(r.get("element"), n) for r, n in rows):
            out.add(nid)
    return out


def fully_satisfied_norms(analysis: dict, hits=None) -> set[str]:
    """要件**全部**判为 yes 的条文 id（且至少有一个要件）。

    这是"该条文的法律效果成立"的唯一机器可判定据：有 no 是被否定，
    有 unclear 是事实未明，都不算成立。

    按模型**原始判定**算，不做照抄降级 —— 照抄只影响渲染时的提示
    （见 undecomposed_norms）。第一版让照抄参与判定，结果凡是模型没拆解
    要件的案子（n05/n11/n01 都这样）一律被拦，把答对的也拦了进去。
    """
    by_norm: dict[str, list[str]] = {}
    for e in analysis.get("elements") or []:
        nid = e.get("norm_id")
        if nid:
            by_norm.setdefault(nid, []).append((e.get("met") or "").strip())
    return {nid for nid, mets in by_norm.items()
            if mets and all(m == "yes" for m in mets)}


def asserts_affirmative(text: str) -> bool:
    """结论是否在主张某项权利/责任成立。"""
    return any(w in (text or "") for w in config.AFFIRMATIVE_PHRASES)


def unbacked_charges(
    analysis: dict,
    crime_vocab: set[str],
    charge_of: dict[str, str] | None = None,
) -> set[str]:
    """结论里点名、却没有任何条文支撑的罪名。

    「结论说构成 X 罪，而 X 罪的条文根本没进这份报告」—— 读者无从核对。
    这比"引用越界"更隐蔽：越界的引用是编造的法条，一眼可疑；
    而罪名的**错位**（引用的是甲条、结论说的是乙罪）看上去一切正常。

    实测（tools/benchmark.py 的 30 条，2026-09-23）抓到多处，全是真问题：
      · k04 案情是投毒杀人，报告"大前提"里却只有【非法拘禁罪】(crim_238)，
        结论写「未构成故意杀人罪」—— 故意杀人罪(232) 压根没出现；
      · k03 结论「构成盗窃罪」，引用的却是 crim_287【利用计算机实施犯罪的
        提示性规定】—— 检索给了条无关的，模型照抄，现有的"引用不越界"拦不住；
      · k05 结论「构成非法拘禁罪」，引用的却是【故意犯罪】等总则条。

    只扫 conclusion（不扫 if_not）：if_not 里常出现"若X则不构成Y罪"这类假设性
    表述，扫它误报会多。结论才是报告的定论。

    ⚠️ 判据是"**读者能不能在这份报告里核对该罪名的条文**"，所以只认
    **本次引用的条文**（+ charge 字段，它本来就由要件表推出、指向被引条文）。
    **不认 possible_charges**：那是模型自己列的备选罪名，不是报告里的法条依据。
    实测吃过这个亏 —— 第一版把 possible_charges 也算支撑，模型只要把结论里的
    罪名同时塞进备选表，检查就失效了。

    ⚠️ 已知盲区：罪名词表来自**原文的【】标记，而一个条文只标一个罪名**。
    刑法常一条含多罪名（第114条标的是【放火罪】，同条还有决水/爆炸/投放危险物质/
    以危险方法危害公共安全），那些没被标记的罪名认不出来 —— 实测 k14 写
    「以危险方法危害公共安全罪」就漏掉了。
    曾试图改用正则从结论里抽罪名来绕过，**结果是灾难**：正则贪婪，
    把「可能构成过失致人死亡罪」整串当成罪名，泛称和正常结论全部误报。
    要真正解决得引入两高《罪名规定》那份完整罪名词表 —— 那是数据工作，不是代码。
    """
    named = {c for c in crime_vocab if c in (analysis.get("conclusion") or "")}
    if not named:
        return set()

    backed: set[str] = set()
    for nid in analysis.get("cited_ids") or []:
        c = (charge_of or {}).get(nid)
        if c:
            backed.add(c)
    if analysis.get("charge"):
        backed.add(analysis["charge"])

    return named - backed


def verify(
    analysis: dict,
    allowed_ids: set[str],
    *,
    banned=None,
    allowed_charges: set[str] | None = None,
    crime_vocab: set[str] | None = None,
    charge_of: dict[str, str] | None = None,
    hits=None,
) -> Verdict:
    v: list[str] = []

    # 1) 引用的法条必须来自检索结果 —— 红线
    cited = set(analysis.get("cited_ids") or [])
    bad = cited - allowed_ids
    if bad:
        v.append(f"FABRICATED_NORM: 模型引用了未检索到的法条 {sorted(bad)}")

    # 2) 要件里出现的 norm_id 也必须在允许集合内
    for el in analysis.get("elements") or []:
        nid = el.get("norm_id")
        if nid and nid not in allowed_ids:
            v.append(f"FABRICATED_NORM: 要件引用了未检索到的法条 {nid}")

    # 2b) 备选罪名里引用的条文同样不能越界（刑事 schema 特有字段）
    for ch in analysis.get("possible_charges") or []:
        nid = ch.get("norm_id")
        if nid and nid not in allowed_ids:
            v.append(f"FABRICATED_NORM: 备选罪名引用了未检索到的法条 {nid}")

    # 2c) charge 是个自由字符串、没有 norm_id，上面几条都盖不到它，
    #     所以必须单独对「本次检索到的条文自带的罪名」这个白名单。
    #     这一条是 charge 能被填出来之后才变得必要的。
    if allowed_charges:
        ch = (analysis.get("charge") or "").strip()
        if ch and ch not in allowed_charges:
            v.append(f"UNKNOWN_CHARGE: 认定的罪名「{ch}」不在本次检索到的条文中")

    # 2d) 结论点名了没有条文支撑的罪名 —— 大前提撑不住结论（刑事特有）
    if crime_vocab:
        un = unbacked_charges(analysis, crime_vocab, charge_of)
    else:
        un = set()
    if un:
        v.append(
            f"UNBACKED_CHARGE: 结论提到「{'、'.join(sorted(un))}」，"
            "但该罪名的条文没有出现在本报告的引用里 —— 无法据以核对"
        )

    # 3) 禁止绝对化承诺。刑事的黑名单更严（不能承诺"肯定无罪""一定缓刑"）
    blob = f"{analysis.get('conclusion') or ''}{analysis.get('if_not') or ''}"
    for w in (banned if banned is not None else config.BANNED_PHRASES):
        if w in blob:
            v.append(f"OVERSOLD: 出现绝对化表述「{w}」")

    # 4) 没有任何法条依据却给了结论 → 降级，避免硬编结论
    if not cited and (analysis.get("conclusion") or "").strip():
        v.append("NO_NORM: 未引用任何法条却给出了结论")

    # 5) 结论推翻自己的要件表 → 降级
    #    上面的 FABRICATED_NORM 管"引用的条文有没有出处"，这一条管
    #    "结论有没有被自己的要件判定撑住"。前者是编造法条，后者是自相矛盾，
    #    而自相矛盾更隐蔽：两份东西都合法，合起来看才知道打架。
    #    两个条件缺一不可：
    #      · 有要件被**明确否定**（has_negated）—— 光"用户没说"(unclear) 不算矛盾；
    #      · 且没有任何一条被引条文的要件全部成立 —— 说明否定之后再无别的依据。
    #    少了第一个条件就是误伤（答对的也会被拦，见 has_negated 的注释）。
    concl = (analysis.get("conclusion") or "").strip()
    if (concl and asserts_affirmative(concl)
            and has_negated(analysis)
            and not fully_satisfied_norms(analysis, hits)):
        v.append(
            "HOLDING_UNSUPPORTED: 结论主张权利/责任成立，而报告里已有要件被"
            "明确否定，且没有任何一条被引条文的要件全部成立 —— 与要件表矛盾"
        )

    return Verdict(passed=not v, violations=v)


def sanitize(analysis: dict, allowed_ids: set[str],
             allowed_charges: set[str] | None = None) -> dict:
    """把越界的引用剔掉，其余原样保留。用于校验失败后的降级重建。"""
    out = dict(analysis)
    out["cited_ids"] = [i for i in (analysis.get("cited_ids") or []) if i in allowed_ids]
    out["elements"] = [
        e for e in (analysis.get("elements") or [])
        if (e.get("norm_id") or "") in allowed_ids
    ]
    if "possible_charges" in out:
        out["possible_charges"] = [
            c for c in (analysis.get("possible_charges") or [])
            if not c.get("norm_id") or c["norm_id"] in allowed_ids
        ]
    # 罪名对不上白名单就撤掉，不能让一个无据的罪名留在报告里
    if allowed_charges:
        ch = (out.get("charge") or "").strip()
        if ch and ch not in allowed_charges:
            out["charge"] = ""
    return out
