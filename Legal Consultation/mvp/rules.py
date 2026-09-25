"""规则矛盾引擎：廉价、可解释、零显存。

弱算力下的第二个适配（见部署方案 §5.3）：法律咨询里相当大比例的"矛盾"
是结构化冲突——金额对不上、日期对不上、说法前后打架、主张没证据。
这些用规则抓又快又准，且与 LLM 相互独立，可作为交叉验证。
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

# 日期：支持完整日期与相对日期（必须带"年月日"锚点，
# 否则"3个月"会被读成"3月"）
DATE_RE = re.compile(
    r"(?:19|20)\d{2}\s*[年./-]\s*(?:0?[1-9]|1[0-2])\s*(?:[月./-]\s*(?:[0-2]?\d|3[01])\s*日?)?"
    r"|(?:去年|今年|前年|明年|上年|本年|本月|这个月|上个月|下个月)\s*(?:0?[1-9]|1[0-2])\s*月"
    r"|(?:0?[1-9]|1[0-2])\s*月\s*(?:[0-2]?\d|3[01])\s*日"
)
# "3个月" 必须整体匹配：备选顺序要把长的写在前面，
# 否则正则引擎会先匹配到"月"，把"3个月"截成"3月"
MONEY_RE = re.compile(
    r"(\d+(?:\.\d+)?)\s*(万元|万块|万|千元|元|块钱)"
)
DURATION_RE = re.compile(
    r"(\d+(?:\.\d+)?)\s*(个月|月|天|年|周|小时)"
)

# 这些说法只是描述了工作时长/顺带提及，不是"约定的还款期限"，
# 不参与期限冲突判定。必须整词匹配：单字匹配会误伤普通文本
#（例如"约定3个月归还"里含"定"字，曾导致该期限被整条丢弃）。
_BENIGN_DURATION_CTX = ("工资", "上班", "做满", "实习", "试用", "干活", "工期")

# 对立词组：命中即高度可疑
OPPOSITE_PAIRS: list[tuple[tuple[str, ...], tuple[str, ...], str]] = [
    (("已经还", "还清了", "已还", "付清", "结清", "偿还完毕", "都还了"),
     ("没还", "未还", "还没还", "未付", "没收到", "拒不归还", "一分没还"),
     "还款与否"),
    (("签了", "签订了", "有合同", "有借条", "有欠条", "打了借条", "写了借条"),
     ("没签", "未签", "没有合同", "没打借条", "无借条", "没有借条", "没有欠条"),
     "书面凭证是否存在"),
    (("同意", "答应", "认可", "承诺", "批准"),
     ("不同意", "没同意", "拒绝", "否认", "没有答应", "未批准"),
     "是否达成一致"),
    (("交付了", "已交付", "给了", "收到货", "收到款项", "已转账", "已付款"),
     ("没交付", "未交付", "没收到", "未收到", "没给", "未付款", "没打款"),
     "是否交付"),
    (("在职", "还在上班", "没有离职", "正常工作"),
     ("离职", "已经辞职", "被辞退", "解除劳动关系", "被开除"),
     "劳动关系状态"),
    (("书面通知", "发了通知", "已告知", "催告过"),
     ("没通知", "未通知", "没告知", "从未催告", "没有催"),
     "是否履行通知义务"),
]

# 这些类型的事实属于"待证事实"：一旦没有证据，就必须提示举证重点
PROVE_ASPECTS = {
    "法律行为", "约定", "违约事实", "损害后果", "因果关系", "主观状态", "程序事实",
}


@dataclass
class Contradiction:
    kind: str          # 矛盾类型
    detail: str        # 具体描述
    severity: float    # 0..1
    source: str = "规则引擎"

    def must_disclose(self) -> bool:
        return self.severity >= 0.6


@dataclass
class RuleResult:
    contradictions: list[Contradiction] = field(default_factory=list)
    to_prove: list[str] = field(default_factory=list)     # 待证事实
    unilateral: list[str] = field(default_factory=list)   # 仅单方陈述、无证据的事实


def _hits(text: str, words: tuple[str, ...]) -> list[str]:
    return [w for w in words if w in text]


def analyse(facts: list[dict]) -> RuleResult:
    """facts: [{"id": "A1", "text": "...", "aspect": "...", "evidence": ...,
                "asserted_by": "咨询人"}]"""
    res = RuleResult()
    texts = [(f.get("id") or "?", f.get("text") or "") for f in facts]
    if not texts:
        return res

    # ---- 规则 1：同一维度出现多个不同数值（金额 / 期限 / 日期）----
    # 日期与期限是**不同维度**，不能互相比较（否则"去年3月"和"说好3个月"
    # 会被误判成冲突）。而且必须先匹配日期并遮蔽其区间，
    # 否则"2024年3月1日"会被期限正则拆成"2024年"+"3月"。
    # masked 必须在 label 循环外：轮到"期限"时还要用到前面"日期"收集的区间
    masked: dict[str, list[tuple[int, int]]] = {}
    for label, pat, sev in (
        ("金额", MONEY_RE, 0.65),
        ("日期", DATE_RE, 0.65),
        ("期限", DURATION_RE, 0.5),
    ):
        seen: dict[str, list[str]] = {}
        for fid, t in texts:
            text_for_match = t
            if label == "期限":
                # 把已识别的日期区间替换成等长占位符，避免日期被当成期限
                chars = list(t)
                for _fid, spans in masked.items():
                    if _fid != fid:
                        continue
                    for s, e in spans:
                        for k in range(s, min(e, len(chars))):
                            chars[k] = "\u3000"
                text_for_match = "".join(chars)
            for m in pat.finditer(text_for_match):
                # 遮蔽只是把字符换成占位符，串长不变，
                # 所以组的原文要用原串按同一区间取，不能直接从遮蔽串上取
                parts = []
                for gi in range(1, (m.re.groups or 0) + 1):
                    g = m.group(gi)
                    if g:
                        parts.append(t[m.start(gi):m.end(gi)])
                val = "".join(parts).replace(" ", "") or m.group(0).replace(" ", "")
                val = val.strip()
                if not val:
                    continue
                if label == "期限" and any(c in t for c in _BENIGN_DURATION_CTX):
                    continue
                seen.setdefault(val, []).append(fid)
                if label == "日期":
                    masked.setdefault(fid, []).append(m.span())
        if len(seen) >= 2:
            vals = " / ".join(f"{v}（{','.join(ids)}）" for v, ids in seen.items())
            res.contradictions.append(Contradiction(
                kind="数据冲突",
                detail=f"材料中出现多个不同{label}：{vals}，需核实以哪个为准",
                severity=sev,
            ))

    # ---- 规则 2：对立表述同时出现 ----
    for pos, neg, topic in OPPOSITE_PAIRS:
        for i in range(len(texts)):
            for j in range(i + 1, len(texts)):
                fid_a, ta = texts[i]
                fid_b, tb = texts[j]
                if (_hits(ta, pos) and _hits(tb, neg)) or (_hits(ta, neg) and _hits(tb, pos)):
                    res.contradictions.append(Contradiction(
                        kind="主张对立",
                        detail=(f"关于「{topic}」，[{fid_a}] 与 [{fid_b}] 表述相反，"
                                f"构成事实争点"),
                        severity=0.8,
                    ))

    # ---- 规则 3：无证据支撑的单方陈述 → 待证事实 ----
    for f in facts:
        fid = f.get("id") or "?"
        text = (f.get("text") or "").strip()
        if not text:
            continue
        if f.get("evidence") or f.get("admitted"):
            continue
        if f.get("aspect") in PROVE_ASPECTS:
            res.to_prove.append(f"[{fid}] {text}")
            if (f.get("asserted_by") or "咨询人") == "咨询人":
                res.unilateral.append(f"[{fid}] {text}")

    # 去重 + 按严重度排序
    uniq: dict[str, Contradiction] = {}
    for c in res.contradictions:
        uniq.setdefault(c.detail, c)
    res.contradictions = sorted(uniq.values(), key=lambda c: (-c.severity, c.kind))
    return res
