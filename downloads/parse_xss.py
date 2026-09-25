"""把抓到的《中华人民共和国刑事诉讼法（2018年修正）》全文 HTML 解析成结构化 JSON。

来源：甘肃省人民检察院
      http://125.75.96.177/info/1223/28625.htm
（与刑法/民法典那两份同一套路：找**权威机关网站**上的全文，
 不用百科、不用二手转载 —— 条号与条文必须能逐字对上原文。）

与 parse_criminal.py 的关键差异：
1. **没有【罪名】标记** —— 刑诉法是程序法，条文不带罪名。
   所以这里**不产出 `charge` 字段**，`verify.charge_names()` 也不会认它
   （它靠 `short == "刑法"` 判罪名，见下面第 3 点的警告）。
2. **没有「之一」条号** —— 2018 修正后是连续的 1~308 条。
3. ⚠️⚠️ 每条必须写 `short = "刑事诉讼法"`，**不能写"刑法"**。
   `verify.is_charge_name()` 用 `short == "刑法"` 判断"这条带不带罪名"，
   写成"刑法"会让刑诉法条文被当成罪名条文，`derive_charge()` 随即
   从程序法条文里"推导"出罪名来 —— 那是纯粹的胡说。
4. 正文里有大量**条间援引**（"依照本法第二百零一条"），所以切分必须
   只在**行首**的条号处切，不能见"第X条"就切。

用法：python parse_xss.py
输出：B:\\demo\\downloads\\procedure_criminal_articles.json
"""
from __future__ import annotations

import json
import re
from pathlib import Path

SRC = Path(r"B:\demo\downloads\xss.html")
OUT = Path(r"B:\demo\downloads\procedure_criminal_articles.json")

# 只在**行首**匹配条号 —— 正文里的"依照本法第二百零一条"不能被当成新条
ART_RE = re.compile(r"^第([一二三四五六七八九十百千零两]+)条[\s\u3000]*(.*)$", re.S)
# 编 / 章 / 节，用来给 tags 提供层级信息（与民法典那份一致的做法）
STRUCT_RE = re.compile(r"^(第[一二三四五六七八九十]+编|第[一二三四五六七八九十]+章|第[一二三四五六七八九十]+节)\s*(.*)$")

_CN = {"零": 0, "一": 1, "二": 2, "两": 2, "三": 3, "四": 4,
       "五": 5, "六": 6, "七": 7, "八": 8, "九": 9}


def cn2int(t: str) -> int | None:
    """中文数字 → 整数。与 parse_criminal.py 同一套（十=10、百=100、千=1000）。"""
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


def strip_html(raw: str) -> str:
    """去标签取纯文本。先把 script/style 整块丢掉，否则样式会混进条文。"""
    t = re.sub(r"<(script|style)[^>]*>.*?</\1>", "", raw, flags=re.S | re.I)
    # 块级标签换成换行 —— 条号"在不在行首"完全依赖这一步
    t = re.sub(r"<br\s*/?>|</p>|</div>|</tr>|</h\d>", "\n", t, flags=re.I)
    t = re.sub(r"<[^>]+>", "", t)
    t = t.replace("&nbsp;", " ").replace("&ldquo;", "“").replace("&rdquo;", "”")
    t = re.sub(r"&[a-zA-Z]+;", "", t)
    t = re.sub(r"[ \t\u3000]+", " ", t)
    t = re.sub(r"\n\s*\n+", "\n", t)
    return t


def parse() -> list[dict]:
    text = strip_html(SRC.read_text(encoding="utf-8"))

    # 只从"第一条"开始 —— 前面是网页导航和目录
    start = text.find("\n第一条")
    if start < 0:
        start = text.find("第一条")
    body = text[start:]

    articles: list[dict] = []
    buf_no: str | None = None
    buf: list[str] = []
    book = chapter = section = ""

    def flush():
        if buf_no is None:
            return
        raw = "\n".join(x for x in buf).strip()
        if not raw:
            return
        # 去掉条文里夹带的换行，统一成一段（检索与渲染都按整条处理）
        raw = re.sub(r"\s*\n\s*", "", raw)
        num = cn2int(buf_no)
        articles.append({
            "no": f"第{buf_no}条",
            "num": num,
            "text": raw,
            "book": book, "chapter": chapter, "section": section,
        })

    for line in body.split("\n"):
        line = line.strip()
        if not line:
            continue
        ms = STRUCT_RE.match(line)
        if ms and len(line) < 40:      # 纯标题行才当结构
            kind, title = ms.group(1), ms.group(2).strip()
            if kind.endswith("编"):
                book, chapter, section = f"{kind} {title}", "", ""
            elif kind.endswith("章"):
                chapter, section = f"{kind} {title}", ""
            else:
                section = f"{kind} {title}"
            continue
        m = ART_RE.match(line)
        if m:
            flush()
            buf_no, buf = m.group(1), [m.group(2)]
        elif buf_no is not None:
            buf.append(line)
    flush()
    return articles


def repair_sequence(arts: list[dict]) -> list[str]:
    """把**源站笔误**的条号补正，并把每一处改动大声报出来。

    实测（2026-09-25）：源站把「第三百零一条」写成了「第二百零一条」——
    那条夹在第 300 与第 302 条之间，内容是在逃人员自动投案后终止审理，
    属第五编第五章"强制医疗程序"，不可能是第 201 条。
    结果就是 **201 出现两次、301 缺失**。

    ⚠️ 这里只按"顺序断了"来补，**不是**无脑按位置重编号：
    只有当前条号 <= 前一条时（明显倒序）才改写，并记下改动。
    漏条（源站真缺条文）不会被掩盖 —— 那种情况顺序不倒退，
    只会在末尾报缺号。
    """
    notes: list[str] = []
    prev = 0
    for a in arts:
        n = a["num"]
        if n is None:
            continue
        if n <= prev:               # 倒序 —— 源站笔误
            expected = prev + 1
            notes.append(f"{a['no']} → 第{expected}条（原文为「{a['no']}」，"
                         f"但它排在 {prev} 与后一条之间，属源站笔误）")
            a["no"] = f"第{expected}条"
            a["num"] = expected
            n = expected
        prev = n
    return notes


def main() -> None:
    arts = parse()
    notes = repair_sequence(arts)
    OUT.write_text(json.dumps(arts, ensure_ascii=False, indent=1), encoding="utf-8")

    nums = [a["num"] for a in arts if a["num"]]
    print(f"解析出 {len(arts)} 条，编号 {min(nums)} ~ {max(nums)}")
    if notes:
        print("⚠️ 补正了源站笔误：")
        for n in notes:
            print(f"    {n}")
    miss = [i for i in range(1, max(nums) + 1) if i not in set(nums)]
    dup = sorted({n for n in nums if nums.count(n) > 1})
    print(f"缺号：{miss or '无'}")
    print(f"重复：{dup or '无'}")
    print(f"最短条文 {min(len(a['text']) for a in arts)} 字，"
          f"最长 {max(len(a['text']) for a in arts)} 字")
    print(f"→ {OUT}")

    # 抽查几条关键条文，确认切分没串行、补正补对了
    for want in (15, 67, 81, 201, 301, 308):
        a = next((x for x in arts if x["num"] == want), None)
        print(f"  第{want}条：{(a['text'][:56] + '…') if a else '✗ 缺失'}")


if __name__ == "__main__":
    main()
