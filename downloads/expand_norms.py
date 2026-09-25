"""把《民法典》**全量 1260 条**写进民事法条库。

前身（expand_norms.py.bak-87targets）只写 resolved_targets.json 里那 87 条精选条文。
现在改成遍历全部 1260 条 —— 因为 115 条的库会让大量民事问题落进「库外」被拒答。
其余两部法（劳动合同法 lcl_*、民间借贷司法解释 sppi_*）不在本脚本范围内，原样保留。

三件事一起做：
  1. 新增：1260 条里尚未入库的，全部补上
  2. 清洗：已入库条文的 text 用**修好污染的解析结果**刷新
     （旧解析把章/节/分编标题粘进了上一条正文，线上有 5 条中招：
       civil_680/734/1092/1207/1217，另 civil_157 粘了节标题）
  3. 打标：tags = 手工 tags（resolved_targets.json，保留）+ 编/章（从原文顺序推出）
     —— tags 参与 BM25 索引（mvp/norms.py 的 BM25 构造），不只是元数据

数据源与"条号由原文反查"的规矩同前：条号↔内容一律来自 mfd_articles.json，
结构（编/章）也由文档顺序推出，**都不靠记忆**。
v1 的教训：手写「第 1243 条 = 饲养动物」错一处，后续整段错位。

用法：
    python expand_norms.py            # 预演
    python expand_norms.py --apply    # 真写
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ARTICLES = Path(r"B:\demo\downloads\mfd_articles.json")
TARGETS_F = Path(r"B:\demo\downloads\resolved_targets.json")
NORMS = Path(r"B:\demo\Legal Consultation\data\norms\articles.jsonl")

LAW = "中华人民共和国民法典"
SHORT = "民法典"
SOURCE = "新华社受权发布《中华人民共和国民法典》全文"
EFFECTIVE_FROM = "2021-01-01"


def main() -> None:
    apply = "--apply" in sys.argv
    src: dict[str, dict] = json.loads(ARTICLES.read_text(encoding="utf-8"))
    hand: dict[str, str] = json.loads(TARGETS_F.read_text(encoding="utf-8"))

    # 读现有库：注释行原样保留，JSON 行按 id 建索引
    lines = NORMS.read_text(encoding="utf-8").splitlines()
    head: list[str] = []
    order: list[str] = []            # 保持原有行序
    rows: dict[str, dict] = {}
    for line in lines:
        s = line.strip()
        if not s or s.startswith("#"):
            head.append(line)
            continue
        r = json.loads(s)
        rows[r["id"]] = r
        order.append(r["id"])

    def struct_tags(rec: dict) -> list[str]:
        """编/章 标签，由解析出的文档结构给出。"""
        out: list[str] = []
        bian = (rec.get("bian") or "").strip()
        zhang = (rec.get("zhang") or "").strip()
        if bian:
            out.append(bian if bian == "附则" else f"{bian}编")
        if zhang:
            out.append(f"{zhang}章")
        return out

    added = refreshed = 0
    new_ids: list[str] = []

    for k in sorted(src, key=int):
        num = int(k)
        rec = src[k]
        nid = f"civil_{num}"
        hand_tags = [t.strip() for t in (hand.get(k) or "").split(",") if t.strip()]

        if nid in rows:
            r = rows[nid]
            # ⚠️ 已入库的条目，tags 一律以**库里现有的**为准，不以 resolved_targets.json 为准。
            # 实测有 17 条的手工 tags 不在那个文件里（resolved_targets 只覆盖 87 条），
            # 一度被结构标签整个覆盖掉 —— 其中包括 civil_188/192/195 的
            # 「诉讼时效」「时效抗辩」「时效届满」，而 TIME_BOOST_TAGS 正是靠它们生效的，
            # 丢了等于把诉讼时效这条产品价值点弄哑。手工标签一个都不能丢。
            base = list(r.get("tags") or [])
        else:
            base = hand_tags
        tags = base + [t for t in struct_tags(rec) if t not in base]

        if nid in rows:
            r = rows[nid]
            changed = False
            if r.get("text") != rec["text"]:
                r["text"] = rec["text"]          # 洗掉粘进来的标题
                changed = True
            if r.get("no") != rec["no"]:
                r["no"] = rec["no"]
                changed = True
            if r.get("tags") != tags:
                r["tags"] = tags
                changed = True
            r.setdefault("effective_from", EFFECTIVE_FROM)
            r.setdefault("source", SOURCE)
            if changed:
                refreshed += 1
        else:
            rows[nid] = {
                "id": nid,
                "law": LAW,
                "short": SHORT,
                "no": rec["no"],
                "num": num,
                "text": rec["text"],
                "hierarchy": "法律",
                "status": "effective",
                "tags": tags,
                "effective_from": EFFECTIVE_FROM,
                "source": SOURCE,
            }
            order.append(nid)
            new_ids.append(nid)
            added += 1

    civil_existing = sum(1 for i in order if i.startswith("civil_"))
    print(f"民法典全量 {len(src)} 条")
    print(f"  新增     {added} 条")
    print(f"  刷新     {refreshed} 条（正文/标签有变动，含被污染的）")
    print(f"  库内 civil_* 合计 {civil_existing} 条；库总行数 {len(order)} 条")

    if not apply:
        print("\n（预演模式，未写入。加 --apply 真写）")
        return

    out = head + [json.dumps(rows[i], ensure_ascii=False) for i in order]
    NORMS.write_text("\n".join(out) + "\n", encoding="utf-8")
    print(f"\n已写入 {NORMS}")


if __name__ == "__main__":
    main()
