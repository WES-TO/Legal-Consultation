"""把抓到的《民法典》全文 HTML 解析成 {条号: 条文} 的 JSON。

来源：贵州省人大网转载新华社受权发布的全文
      https://www.gzrd.gov.cn/xwzx/rdyw/202006/t20200602_77652025.html

要点：
- 每段在一个 <p> 里；
- 条文以「第一千一百六十五条　」开头，但**多款条文的第 2 款另起一段且不带条号**，
  必须并回上一条，否则条文会被截断（这是最容易错的地方）；
- 编标题是 <p><strong>…</strong></p>，跳过。

⚠️ 2026-09-23 修的一个真 bug（原版本只跳过 <strong> 标题）：
    章/节/分编标题是**普通 <p>**、不带 <strong>，所以既没被识别成标题、
    也匹配不上条文的 ART_RE，于是掉进「续段」分支被**拼进上一条条文的正文**。
    实测污染了 86+8 条，例如：
      第 12 条尾部  「…依照其规定。第二章 自然人 第一节 民事权利能力和民事行为能力」
      第 204 条尾部 「…当事人另有约定的除外。第一分编 通则」
    线上库里已有 5 条中招（civil_680/734/1092/1207/1217 另 157）。

    现在：按「第X编／第X分编／第X章／第X节」模式识别并**分离**出结构，
    写进 bian/fenbian/zhang/jie 字段；再加一道 HEADING_LIKE 兜底 ——
    凡是长得像标题却没被认出来的一律跳过并报警。
    **根因不是"漏了分编"，而是"没被认出来的段落会静默掉进续段分支"。**

用法：python parse_mfd.py
输出：B:\\demo\\downloads\\mfd_articles.json
      {条号: {no, text, bian, fenbian, zhang, jie}}
"""
from __future__ import annotations

import json
import re
from pathlib import Path

SRC = Path(r"B:\demo\downloads\mfd.html")
OUT = Path(r"B:\demo\downloads\mfd_articles.json")

# 中文条号：第一千一百六十五条
ART_RE = re.compile(r"^第([一二三四五六七八九十百千零两]+)条[\s\u3000]*(.*)$", re.S)
# 编/分编/章/节标题。结构一律**由文档顺序推导**，不写死条号范围 ——
# 这是本项目最硬的一条规矩：手写「第 1243 条 = 饲养动物」错一处，整段错位。
BIAN_RE = re.compile(r"^第([一二三四五六七八九十]+)编[\s\u3000]*(.+)$")
# 「分编」是编与章之间的一层（合同编：第一分编 通则／第二分编 典型合同／第三分编 准合同）。
FENBIAN_RE = re.compile(r"^第([一二三四五六七八九十]+)分编[\s\u3000]*(.+)$")
ZHANG_RE = re.compile(r"^第([一二三四五六七八九十]+)章[\s\u3000]*(.+)$")
JIE_RE = re.compile(r"^第([一二三四五六七八九十]+)节[\s\u3000]*(.+)$")
# 兜底：长得像任何一种结构性标题。凡命中它、却没被上面某个具体模式认出来的，
# 一律跳过并报警 —— 宁可丢一个标题，也绝不能让它静默粘进正文。
HEADING_LIKE = re.compile(r"^第[一二三四五六七八九十]+(?:分编|编|章|节)")

_CN = {"零": 0, "一": 1, "二": 2, "两": 2, "三": 3, "四": 4,
       "五": 5, "六": 6, "七": 7, "八": 8, "九": 9}


def cn2int(t: str) -> int | None:
    """中文数字转阿拉伯。1290 以内够用（民法典共 1260 条）。"""
    if not t:
        return None
    total, section, number = 0, 0, 0
    for ch in t:
        if ch in _CN:
            number = _CN[ch]
        elif ch == "十":
            section += (number or 1) * 10
            number = 0
        elif ch == "百":
            section += (number or 1) * 100
            number = 0
        elif ch == "千":
            section += (number or 1) * 1000
            number = 0
        else:
            return None
    return total + section + number


def clean(s: str) -> str:
    s = re.sub(r"<[^>]+>", "", s)          # 去标签
    s = s.replace("\u3000", " ")            # 全角空格 → 普通空格
    s = re.sub(r"&nbsp;?", " ", s)
    s = re.sub(r"&[a-zA-Z]+;", "", s)
    return s.strip()


def main() -> None:
    raw = SRC.read_bytes().decode("utf-8")
    paras = re.findall(r"<p[^>]*>(.*?)</p>", raw, re.S)

    articles: dict[int, dict] = {}
    cur: int | None = None
    # 当前所处的编/分编/章/节，由文档顺序推导
    bian = fenbian = zhang = jie = ""
    warnings: list[str] = []

    for p in paras:
        text = clean(p)
        if not text:
            continue
        strong = "<strong>" in p
        in_body = cur is not None          # 目录区（还没出现任何条文）不报警

        # 附则：单独一段，不是「第X编」
        if text == "附则":
            bian, fenbian, zhang, jie = "附则", "", "", ""
            continue

        m = BIAN_RE.match(text)
        if m:
            bian, fenbian, zhang, jie = m.group(2).strip(), "", "", ""
            continue

        m = FENBIAN_RE.match(text)
        if m:
            fenbian, zhang, jie = m.group(2).strip(), "", ""
            continue

        m = ZHANG_RE.match(text)
        if m:
            zhang, jie = m.group(2).strip(), ""
            continue

        m = JIE_RE.match(text)
        if m:
            jie = m.group(2).strip()
            continue

        m = ART_RE.match(text)
        if m:
            num = cn2int(m.group(1))
            if num is None:
                continue
            cur = num
            articles[num] = {
                "no": f"第{m.group(1)}条",
                "text": m.group(2).strip(),
                "bian": bian,
                "fenbian": fenbian,
                "zhang": zhang,
                "jie": jie,
            }
            continue

        # 兜底：像标题但上面都没认出来。**绝不并进正文**，跳过并报警。
        if HEADING_LIKE.match(text):
            if in_body:
                warnings.append(f"para: {text[:40]!r}")
            continue

        # 续段：属于上一条的第 2/3 款
        if cur is not None:
            articles[cur]["text"] += text
        elif strong:
            pass                          # 标题/目录/通过日期，跳过

    OUT.write_text(
        json.dumps({str(k): v for k, v in sorted(articles.items())},
                   ensure_ascii=False, indent=1),
        encoding="utf-8",
    )

    print(f"解析出 {len(articles)} 条 -> {OUT}")
    nums = sorted(articles)
    print(f"条号范围: {nums[0]} ~ {nums[-1]}")
    missing = [n for n in range(nums[0], nums[-1] + 1) if n not in articles]
    print(f"缺号: {missing if missing else '无（连续完整）'}")

    # ---- 本次修复的验收 ----
    # 注意：民法典正文里**本来就有**「本编第三章第一节」这类交叉引用（第108、497 条等），
    # 所以不能用"text 含 第X章"当污染判据 —— 真正的污染特征是标题**粘在正文末尾**。
    TAIL = re.compile(r"第[一二三四五六七八九十]+(?:分编|编|章|节)[\s\u3000]*[^。；，]{0,30}$")
    bad = [k for k in nums if TAIL.search(articles[k]["text"])]
    print()
    print(f"正文以标题结尾（真污染）: {bad or '无（干净）'}")

    print(f"未识别的标题（已跳过，未污染正文）: {warnings or '无'}")

    # 编 → 条号范围，确认结构是按顺序推出来的
    print()
    print("编 → 条号范围：")
    order: list[list] = []
    for n in nums:
        b = articles[n]["bian"]
        if order and order[-1][0] == b:
            order[-1][2] = n
        else:
            order.append([b, n, n])
    for b, lo, hi in order:
        print(f"   {b or '(未标注)':10} {lo:>5} ~ {hi}")

    # 抽查
    print()
    for k in (1, 12, 204, 595, 1207, 1260):
        if k in articles:
            a = articles[k]
            print(f"[{k}] {a['no']}  编={a['bian']} 分编={a['fenbian']} "
                  f"章={a['zhang']} 节={a['jie']}")
            print(f"     {a['text'][:80]}")


if __name__ == "__main__":
    main()
