"""把抓到的《中华人民共和国刑法（2023年修正）》全文 HTML 解析成结构化 JSON。

来源：四川省公安厅
      http://gat.sc.gov.cn/scgat/c108968/2024/10/15/6914533aa6954b4f9c780a340c418735.shtml

与民法典那份的关键差异：
1. 条文外面多套了一层 <span>（去标签后无影响）；
2. **有「之一」「之二」条号**（刑法修正案加条留下的），共 53 条，
   必须单独编号，否则会被当成主条号，把 133 和 133 之一搅在一起；
3. **犯罪条文自带【罪名】标记**（如 "第一百三十三条　【交通肇事罪】…"），
   总则条文没有。罪名直接从原文抽，不用外挂两高罪名表。

用法：python parse_criminal.py
输出：B:\\demo\\downloads\\criminal_articles.json
"""
from __future__ import annotations

import json
import re
from pathlib import Path

SRC = Path(r"B:\demo\downloads\xf.html")
OUT = Path(r"B:\demo\downloads\criminal_articles.json")

# 第X条 / 第X条之一 / 第X条之二 …
ART_RE = re.compile(
    r"^第([一二三四五六七八九十百千零两]+)条(之([一二三四五六七八九十]+))?[\s\u3000]*(.*)$",
    re.S,
)
# 条文里自带的罪名标记
CHARGE_RE = re.compile(r"^【([^】]{1,20})】")

_CN = {"零": 0, "一": 1, "二": 2, "两": 2, "三": 3, "四": 4,
       "五": 5, "六": 6, "七": 7, "八": 8, "九": 9}


def cn2int(t: str) -> int | None:
    if not t:
        return None
    total = section = number = 0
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
    s = s.replace("\u3000", " ")
    s = re.sub(r"&nbsp;?", " ", s)
    s = re.sub(r"&[a-zA-Z]+;", "", s)
    return s.strip()


def main() -> None:
    raw = SRC.read_bytes().decode("utf-8")
    paras = re.findall(r"<p[^>]*>(.*?)</p>", raw, re.S)

    articles: dict[str, dict] = {}
    order: list[str] = []
    cur: str | None = None

    for p in paras:
        text = clean(p)
        if not text:
            continue

        m = ART_RE.match(text)
        if m:
            num = cn2int(m.group(1))
            if num is None:
                continue
            suffix = m.group(2) or ""          # "之一" / "之二" / ""
            body = m.group(4).strip()

            if suffix:                          # 之一 → id 用 crim_133.1
                sub = cn2int(m.group(3)) or 1
                aid = f"crim_{num}.{sub}"
            else:
                aid = f"crim_{num}"

            if aid in articles:                 # 重复条号，保留更长的那份
                if len(body) <= len(articles[aid]["text"]):
                    continue

            charge = None
            cm = CHARGE_RE.match(body)
            if cm:
                charge = cm.group(1)
                body = body[cm.end():].strip()  # 罪名标记从正文里摘掉

            articles[aid] = {
                "no": f"第{m.group(1)}条{suffix}",
                "num": num,
                "sub": (cn2int(m.group(3)) or 0) if suffix else 0,
                "charge": charge,
                "text": body,
            }
            if aid not in order:
                order.append(aid)
            cur = aid

        elif cur is not None:
            # 续段：多款条文的第 2/3 款另起一段且不带条号，必须并回上一条。
            # 跳过分编/分章标题（如「第一编 总则」「第一章 任务和基本原则」）。
            if re.match(r"^第[一二三四五六七八九十]+[编章节]", text):
                continue
            articles[cur]["text"] += text

    OUT.write_text(
        json.dumps({k: articles[k] for k in order}, ensure_ascii=False, indent=1),
        encoding="utf-8",
    )

    nums = sorted(int(k.split("_")[1].split(".")[0]) for k in order)
    print(f"解析出 {len(articles)} 条 -> {OUT}")
    print(f"主条号范围: {nums[0]} ~ {nums[-1]}")
    missing = [n for n in range(nums[0], nums[-1] + 1) if n not in set(nums)]
    print(f"缺号: {missing if missing else '无（连续完整）'}")
    subs = [k for k in order if "." in k]
    print(f"带「之一/之二」的条文: {len(subs)} 条")
    charges = [a["charge"] for a in articles.values() if a["charge"]]
    print(f"带罪名的条文: {len(charges)} 条")

    for k in ("crim_133", "crim_133.1", "crim_233", "crim_16", "crim_264"):
        a = articles.get(k)
        if a:
            print(f"\n[{k}] {a['no']}  罪名={a['charge']}")
            print(f"  {a['text'][:110]}")


if __name__ == "__main__":
    main()
