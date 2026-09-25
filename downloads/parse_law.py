"""通用法条 HTML 解析器：政府网站的法条全文页 → {条号: {no, text, 章, 节}}。

解析逻辑**逐条抄自 parse_mfd.py**（那份是民法典专用、已过实测检验），
这里抽成通用版供扩库复用。**刻意不改 parse_mfd.py** —— 民法典那条管线
在线上跑着，不碰。

沿用 parse_mfd.py 的三条硬规矩（都是踩过坑换来的）：
  1. **多款条文的第 2 款另起一段且不带条号**，必须并回上一条，否则条文被截断；
  2. 章/节标题是**普通 <p>**、不带 <strong>，若既不识别成标题又匹配不上条号，
     会静默掉进「续段」分支、**粘进上一条正文**（线上污染过 6 条）；
     所以加了 HEADING_LIKE 兜底：像标题却没认出来的一律跳过并报警；
  3. **条号↔内容一律来自原文，结构由文档顺序推导，都不靠记忆** ——
     手写「第 N 条 = 某某」错一处，后续整段错位。

用法：
    python parse_law.py <源.html> <输出.json> "<法律名>"
    python parse_law.py xfz.html xfz_articles.json 消费者权益保护法
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

# 中文条号：第一百五十四条
ART_RE = re.compile(r"^第([一二三四五六七八九十百千零两]+)条[\s　]*(.*)$", re.S)
BIAN_RE = re.compile(r"^第([一二三四五六七八九十]+)编[\s　]*(.+)$")
FENBIAN_RE = re.compile(r"^第([一二三四五六七八九十]+)分编[\s　]*(.+)$")
ZHANG_RE = re.compile(r"^第([一二三四五六七八九十]+)章[\s　]*(.+)$")
JIE_RE = re.compile(r"^第([一二三四五六七八九十]+)节[\s　]*(.+)$")
HEADING_LIKE = re.compile(r"^第[一二三四五六七八九十]+(?:分编|编|章|节)")

_CN = {"零": 0, "一": 1, "二": 2, "两": 2, "三": 3, "四": 4,
       "五": 5, "六": 6, "七": 7, "八": 8, "九": 9}


def cn2int(t: str) -> int | None:
    """中文数字转阿拉伯。千以内够用（最长的是民法典 1260 条）。"""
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
    s = re.sub(r"<[^>]+>", "", s)
    s = s.replace("　", " ")
    s = re.sub(r"&nbsp;?", " ", s)
    s = re.sub(r"&[a-zA-Z]+;", "", s)
    return s.strip()


def parse(path: Path) -> tuple[dict[int, dict], list[str]]:
    raw = path.read_bytes().decode("utf-8", "replace")
    paras = re.findall(r"<p[^>]*>(.*?)</p>", raw, re.S)

    articles: dict[int, dict] = {}
    cur: int | None = None
    bian = fenbian = zhang = jie = ""
    warnings: list[str] = []

    for p in paras:
        text = clean(p)
        if not text:
            continue
        in_body = cur is not None
        if text == "附则":
            bian, fenbian, zhang, jie = "附则", "", "", ""
            continue
        for rx, slot in ((BIAN_RE, "bian"), (FENBIAN_RE, "fenbian"),
                         (ZHANG_RE, "zhang"), (JIE_RE, "jie")):
            m = rx.match(text)
            if m:
                if slot == "bian":
                    bian, fenbian, zhang, jie = m.group(2).strip(), "", "", ""
                elif slot == "fenbian":
                    fenbian, zhang, jie = m.group(2).strip(), "", ""
                elif slot == "zhang":
                    zhang, jie = m.group(2).strip(), ""
                else:
                    jie = m.group(2).strip()
                break
        else:
            m = ART_RE.match(text)
            if m:
                num = cn2int(m.group(1))
                if num is None:
                    continue
                cur = num
                articles[num] = {"no": f"第{m.group(1)}条",
                                 "text": m.group(2).strip(),
                                 "bian": bian, "fenbian": fenbian,
                                 "zhang": zhang, "jie": jie}
                continue
            if HEADING_LIKE.match(text):
                if in_body:
                    warnings.append(f"未识别标题: {text[:40]!r}")
                continue
            if cur is not None:
                articles[cur]["text"] += text
    return articles, warnings


def report(articles: dict[int, dict], warnings: list[str], name: str) -> None:
    nums = sorted(articles)
    missing = [n for n in range(nums[0], nums[-1] + 1) if n not in articles] if nums else []
    # 真污染判据：条文正文**以标题结尾**（民法典正文里本来就有「本编第三章第一节」
    # 这类交叉引用，所以不能拿「含第X章」当判据 —— 见 parse_mfd.py 的注释）
    tail = re.compile(r"第[一二三四五六七八九十]+(?:分编|编|章|节)[\s　]*[^。；，]{0,30}$")
    bad = [k for k in nums if tail.search(articles[k]["text"])]
    print(f"《{name}》解析出 {len(articles)} 条，范围 {nums[0]}~{nums[-1]}")
    print(f"  缺号: {missing or '无（连续完整）'}")
    print(f"  正文以标题结尾（真污染）: {bad or '无（干净）'}")
    print(f"  未识别标题（已跳过）: {warnings[:3] or '无'}")
    # 章节分布
    order: list[list] = []
    for n in nums:
        z = articles[n]["zhang"]
        if order and order[-1][0] == z:
            order[-1][2] = n
        else:
            order.append([z, n, n])
    print("  章 → 条号范围: " + "；".join(f"{z or '(未标注)'} {lo}~{hi}" for z, lo, hi in order))


def main() -> None:
    if len(sys.argv) < 4:
        raise SystemExit(__doc__)
    src, out, name = Path(sys.argv[1]), Path(sys.argv[2]), sys.argv[3]
    articles, warnings = parse(src)
    report(articles, warnings, name)
    out.write_text(json.dumps({str(k): v for k, v in sorted(articles.items())},
                              ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"  → {out}")


if __name__ == "__main__":
    main()
