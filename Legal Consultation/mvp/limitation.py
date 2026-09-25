"""诉讼时效计算器：**由代码算，不由模型算。**

为什么必须单独做这一步（项目自己点名的价值证明点）：
    实测模型会把时效算错 —— 它把「去年3月借款」判成"已超过三年诉讼时效"，
    而实际才过一年多。这不是提示词能修的：**日期间隔的算术不该交给语言模型**。
    它擅长的是"这段话在法律上意味着什么"，不擅长"2025-03 到今天差多少天"。

    所以这一层与 `rules.py` 同源（廉价、可解释、零显存、与模型相互独立）：
    纯规则解析 + 日历算术，模型碰不到。报告里单独成段，
    让"模型说已过、代码说没过"这件事在纸面上看得见 —— 这正是本系统的卖点：
    通用大模型答错、本系统答对。

口径（《民法典》总则编第九章，条文原文由法条库提供，不在此复述）：
    188  三年普通期间；自知道或应当知道权利受损及义务人起算；最长 20 年
    189  同一债务分期履行的，自**最后一期**届满起算
    192  期间届满的效果是"义务人可以抗辩"，不是权利消灭
    194  最后六个月内出现障碍 → **中止**
    195  提出履行请求 / 义务人同意履行 / 提起诉讼或仲裁 → **中断**，重新计算
    196  停止侵害、返还不动产、抚养费等**不适用**时效
    200  按公历年月日计算
    201  按年月计算的，到期月对应日为最后一日

⚠️ 本模块的边界（都写进 `warnings`，不假装算得准）：
    · 用户说的日期多是**月级精度**（"去年3月"），具体哪天无从得知，
      按当月 1 日算，并把这一条明确告诉读者；
    · 中断（195）一旦发生就要**从新起点重算**，而"催款那天"通常只出现在
      口语描述里（"催了好几次"），拿不到确切日期 → 只能把算出的届满日
      标注成**保守下限**，提示人工确认，绝不假装它是最终答案。
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date

from .rules import DATE_RE, DURATION_RE

# 普通诉讼时效期间（《民法典》188 条）
GENERAL_YEARS = 3
# 最长权利保护期间（《民法典》188 条第 2 款）
MAX_YEARS = 20

# 触发条件：用户得**同时在问时间**，才值得算。
# 只有日期没有时效疑问的（"我2024年3月签的合同"）不该让报告多出一段。
TIME_WORDS = (
    "时效", "过期", "还能要", "还能告", "还能起诉", "还能追", "已经过", "好几年",
    "多久", "到现在", "至今", "几年", "超过", "晚了", "来不及", "失效",
)

_REL_YEAR = {"前年": -2, "去年": -1, "上年": -1, "今年": 0, "本年": 0, "明年": 1}
_REL_MONTH = {"本月": 0, "这个月": 0, "上个月": -1, "下个月": 1}

# 履行期限：期限词得挨着"还/付/履行"这类动作，才算"约定的履行期限"。
# 否则「借了3年没还」里的"3年"会被误当成约定的还款期限（那是**经过**的时间）。
_PERFORM_NEAR = ("还", "归还", "付", "履行", "结清", "清偿", "交付", "到期", "期限", "内")

# 中断事由（《民法典》195 条）。分组只为在报告里说清"因为哪一项"。
_INTERRUPT = (
    (195, "权利人提出履行请求", ("催", "要过", "讨", "索要", "要求还", "发微信让他还")),
    (195, "义务人同意履行", ("答应还", "同意还", "承诺还", "说会还", "认账")),
    (195, "提起诉讼或申请仲裁", ("起诉", "诉讼", "仲裁", "告他", "打官司")),
)

# 中止事由（《民法典》194 条）——只认最口语的几种，其余交人工
_SUSPEND = ("不可抗力", "疫情封控", "被关", "失踪", "没有法定代理人")

# 不适用时效的请求权（《民法典》196 条）——命中就别算，算了反而误导
_NO_LIMITATION = (
    "停止侵害", "排除妨害", "排除妨碍", "消除危险",
    "返还不动产", "要回房子", "房产证", "抚养费", "赡养费", "扶养费",
)

# 分期履行（《民法典》189 条）。
# ⚠️ 必须用正则，不能只列词表 —— 用户写的是"分**12**期""分**三**期"，
#    词表里的"分期"这种连写形式根本匹配不到（测试第 ⑥ 组就是这么红的）。
_INSTALLMENT_RE = re.compile(
    r"分\s*(?:\d+|[一二三四五六七八九十]+)\s*期|分期|每期|按月还|分次"
)


def _days_in_month(y: int, m: int) -> int:
    if m == 2:
        leap = y % 4 == 0 and (y % 100 != 0 or y % 400 == 0)
        return 29 if leap else 28
    return [31, 0, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31][m - 1]


def _add_months(d: date, months: int) -> date:
    """按月加，并处理"1月31日 + 1个月"这类越界 —— 夹到目标月最后一天。

    这是《民法典》200/201 条所要求的公历算法；用 `timedelta(days=30*n)` 是错的，
    会把"3个月"算成 90 天（约 3 个月零几天），跨月误差最大到 5 天。
    """
    total = d.year * 12 + (d.month - 1) + months
    y, m = divmod(total, 12)
    m += 1
    return date(y, m, min(d.day, _days_in_month(y, m)))


@dataclass
class Limitation:
    """一次时效计算的完整结果。字段全是**算出来的**，没有估计值混在里面。"""

    start: date | None = None          # 起算日
    due: date | None = None            # 时效期间届满日
    remaining_days: int | None = None  # 距届满还有几天（负数=已过）
    expired: bool | None = None        # 是否已过
    max_due: date | None = None        # 20 年最长保护期届满日
    anchor: date | None = None         # 解析出的基础日期（借款日/受损日）
    anchor_raw: str = ""               # 它在原文里的写法
    period_raw: str = ""               # 约定的履行期限原文写法
    month_precision: bool = False      # 日期只精确到月
    installments: bool = False         # 分期履行（189）
    interruptions: list[str] = field(default_factory=list)   # 中断事由（195）
    suspensions: list[str] = field(default_factory=list)     # 中止事由（194）
    excluded: list[str] = field(default_factory=list)        # 不适用时效（196）
    warnings: list[str] = field(default_factory=list)
    basis_ids: list[str] = field(default_factory=list)       # 依据条文 id

    def triggered(self) -> bool:
        """算出结果了吗。没算出来就不该在报告里占一段。"""
        return self.due is not None


def _resolve_date(raw: str, today: date) -> tuple[date | None, bool]:
    """把匹配到的日期串转成 date，返回 (日期, 是否月级精度)。"""
    s = raw.replace(" ", "")
    # 相对年：去年3月 / 前年8月 / 今年12月
    for word, delta in _REL_YEAR.items():
        if s.startswith(word):
            rest = s[len(word):]
            m = re.search(r"(\d{1,2})月", rest)
            if m:
                return date(today.year + delta, int(m.group(1)), 1), True
            return date(today.year + delta, 1, 1), True
    # 相对月：上个月 / 本月
    for word, delta in _REL_MONTH.items():
        if s.startswith(word):
            d = _add_months(date(today.year, today.month, 1), delta)
            return d, True
    # 绝对：2024年3月1日 / 2024-03-01 / 2024年3月
    m = re.match(r"(\d{4})\s*[年./-]\s*(\d{1,2})", s)
    if m:
        y, mo = int(m.group(1)), int(m.group(2))
        dm = re.search(r"(\d{1,2})\s*日", s)
        if dm:
            try:
                return date(y, mo, int(dm.group(1))), False
            except ValueError:
                pass
        return date(y, mo, 1), True
    # 裸月日：3月1日 —— 年份未知，只能按今年猜（并给警告）
    m = re.match(r"(\d{1,2})\s*月\s*(\d{1,2})\s*日", s)
    if m:
        try:
            return date(today.year, int(m.group(1)), int(m.group(2))), False
        except ValueError:
            return None, False
    return None, False


def _duration_to_months(raw: str) -> int | None:
    """把"3个月/1年/60天"统一折算成月（取整，向下）。"""
    m = re.match(r"(\d+(?:\.\d+)?)\s*(个月|月|天|年|周|小时)", raw)
    if not m:
        return None
    n = float(m.group(1))
    unit = m.group(2)
    if unit in ("个月", "月"):
        return int(round(n))
    if unit == "年":
        return int(round(n * 12))
    if unit == "周":
        return max(0, int(round(n * 7 / 30)))
    if unit == "天":
        return n / 30.0
    return None


def _masked(text: str, spans: list[tuple[int, int]]) -> str:
    """把已识别的日期区间换成等长占位符，避免"2024年3月1日"被期限正则
    拆成"2024年"+"3月"（`rules.py` 里的遮蔽逻辑，这里复用同一套做法）。"""
    chars = list(text)
    for s, e in spans:
        for k in range(s, min(e, len(chars))):
            chars[k] = "　"
    return "".join(chars)


def analyse(text: str, *, today: date | None = None) -> Limitation:
    """从用户原话里算诉讼时效。**只读文本、不调模型、可复现。**

    永远返回一个 `Limitation`；用 `triggered()` 判断有没有算出东西。
    """
    today = today or date.today()
    res = Limitation()
    text = text or ""

    # ---- 0. 先排除"本就不适用诉讼时效"的请求权（196 条）----
    # 这类问题算得再准也是错的，不如直接说明它不适用。
    for w in _NO_LIMITATION:
        if w in text:
            res.excluded.append(w)
    if res.excluded:
        res.basis_ids.append("civil_196")
        return res

    # ---- 1. 触发判断：用户得在问"过没过期" ----
    if not any(w in text for w in TIME_WORDS):
        return res

    # ---- 2. 基础日期：先匹配日期并遮蔽，再找期限 ----
    spans: list[tuple[int, int]] = []
    dates: list[tuple[date, bool, str]] = []
    for m in DATE_RE.finditer(text):
        d, month_prec = _resolve_date(m.group(0), today)
        if d:
            dates.append((d, month_prec, m.group(0).strip()))
            spans.append(m.span())
    if not dates:
        res.warnings.append("没有解析出可用于计算的日期（如「去年3月」「2024年6月1日」）。")
        return res

    # 取**最早**的那个日期当基础日：借贷场景里通常是"借款/交付"那天，
    # 后面出现的往往是催款、起诉等更晚的事。
    anchor, month_prec, anchor_raw = min(dates, key=lambda x: x[0])
    res.anchor, res.month_precision, res.anchor_raw = anchor, month_prec, anchor_raw
    if month_prec:
        res.warnings.append(
            f"「{anchor_raw}」只精确到月，已按当月 1 日计算；"
            "如实际日期在月中或月末，届满日会相应后移。"
        )

    # ---- 3. 履行期届满日：两种写法都要认 ----
    #     (a) 用"期限"表达 —— "说好3个月还"
    #     (b) 用"日期"表达 —— "约定2024年9月1日还款"
    # 第二种一开始漏了，于是「2022年6月1日借…约定2022年9月1日还款」被当成
    # "没有约定履行期"，起算日整整提前了 3 个月、把没过期的算成过期。
    fulfil: date | None = None
    for m in DURATION_RE.finditer(_masked(text, spans)):
        raw = m.group(0).strip()
        # 期限词必须挨着"还/付/履行"，否则「借了3年没还」里的"3年"会被误认成
        # 约定的还款期限（那是**经过**的时间，不是约定的期限）。
        lo, hi = max(0, m.start() - 8), min(len(text), m.end() + 8)
        if not any(k in text[lo:hi] for k in _PERFORM_NEAR):
            continue
        got = _duration_to_months(raw)
        if got:
            fulfil = _add_months(anchor, int(got))
            res.period_raw = raw
            break

    if fulfil is None:
        # (b) 找"另一个日期 + 履行词"——比基础日更晚的那个多半就是约定的还款日
        for d, _mp, raw in dates:
            if d <= anchor:
                continue
            idx = text.find(raw)
            if idx < 0:
                continue
            window = text[max(0, idx - 10): idx + len(raw) + 10]
            if any(k in window for k in _PERFORM_NEAR):
                fulfil = d
                res.period_raw = raw
                break

    # ---- 4. 起算日 ----
    res.basis_ids.append("civil_188")
    if fulfil is not None:
        # 有约定履行期：诉讼时效自履行期限届满之日起算（188 条）
        start = fulfil
    else:
        # 无约定履行期：只能从基础日起算（188 条"知道或应当知道"），并声明这是近似
        start = anchor
        res.warnings.append(
            "未识别到约定的履行期限，已**从基础日期起算**。若属「债权人可随时"
            "要求履行」的情形，诉讼时效实际自**宽限期届满**之日起算，届满日会更晚。"
        )

    # ---- 5. 分期履行（189 条）----
    if _INSTALLMENT_RE.search(text):
        res.installments = True
        if "civil_189" not in res.basis_ids:
            res.basis_ids.append("civil_189")

    # ---- 6. 中断 / 中止 ----
    for _nid, label, words in _INTERRUPT:
        hit = [w for w in words if w in text]
        if hit:
            res.interruptions.append(f"{label}（命中：{hit[0]}）")
            if "civil_195" not in res.basis_ids:
                res.basis_ids.append("civil_195")
    for w in _SUSPEND:
        if w in text:
            res.suspensions.append(w)
            if "civil_194" not in res.basis_ids:
                res.basis_ids.append("civil_194")

    # ---- 7. 算 ----
    res.start = start
    res.due = _add_months(start, GENERAL_YEARS * 12)
    # 20 年最长保护期自「**权利受到损害之日**」起算（188 条第 2 款）。
    # 借贷场景里"权利受损"是**违约那天**（履行期届满），不是借钱那天 ——
    # 所以基准取 `start` 而不是 `anchor`。取 anchor 会把上限算早，
    # 让本还在保护期内的案子被误判成"超过 20 年"。
    res.max_due = _add_months(start, MAX_YEARS * 12)
    res.remaining_days = (res.due - today).days
    res.expired = today > res.due

    if res.max_due and today > res.max_due:
        res.warnings.append(
            f"已超过《民法典》188 条的最长权利保护期（自受损之日起 20 年，"
            f"届满于 {res.max_due.isoformat()}），此时中止、中断均不再适用。"
        )

    if res.interruptions:
        res.warnings.append(
            "检测到可能构成**诉讼时效中断**的事由（195 条）。中断后期间要"
            "**从中断时起重新计算**，而上述届满日没有把中断算进去 —— "
            "**它只是保守下限，实际届满日不早于此**。请提供催款/起诉的具体日期以精算。"
        )
    if res.suspensions:
        res.warnings.append(
            "检测到可能构成**诉讼时效中止**的事由（194 条），仅当障碍发生在"
            "时效期间最后六个月内才发生中止效果，需人工核实具体时间。"
        )
    if res.installments:
        res.warnings.append(
            "本案涉及分期履行：按 189 条，诉讼时效自**最后一期**履行期限届满之日起算，"
            "上述计算以识别到的首个日期为基准，分期情形下请核对最后一期的日期。"
        )

    return res


def summarize(res: Limitation) -> str:
    """一句话结论，供报告与审计日志复用。"""
    if res.basis_ids and res.excluded:
        return f"该请求权不适用诉讼时效（196 条）：{ '、'.join(res.excluded) }"
    if not res.triggered():
        return "未能算出诉讼时效（信息不足）"
    if res.expired is None:
        return "诉讼时效待确认"
    days = abs(res.remaining_days or 0)
    if res.expired:
        return f"诉讼时效已于 {res.due.isoformat()} 届满，距今 {days} 天"
    return f"诉讼时效至 {res.due.isoformat()} 届满，尚有 {days} 天（未过）"
