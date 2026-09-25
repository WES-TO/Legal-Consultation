"""把新解析的整部法律并入民事法条库（data/norms/articles.jsonl）。

本轮新增两部（都是**全量**，不是挑条）：
  · 《消费者权益保护法》 xfz_*   63 条
  · 《食品安全法》       spaq_*  154 条

为什么加这两部：50 条民事实测里，n20（芒果变质食物中毒）和 n39（健身房预付卡
退款）被判「库外拒答」，而它们对应的法条就在这两部法里 —— 库里当时没有。

⚠️ **tags 只从文档结构推导**（章名 + 法律简称），**不从测试案例反推**。
   反推会污染评估集：那样测出来的提升是"针对这几道题调过"，不是泛化。
   如果加完之后 n20/n39 仍被拒，那说明**光扩库不够、得同时改检索** ——
   这本身是有价值的结论，不能靠手工塞关键词把它盖过去。

⚠️ 本脚本**只增不改**：已存在的 id 一律跳过，原库其余行原样保留（含注释行）。
   写之前自动备份到 articles.jsonl.bak-<条数>。

用法：
    python add_laws.py            # 预演，只打印不写
    python add_laws.py --apply    # 真写
"""
from __future__ import annotations

import json
import re
import shutil
import sys
from pathlib import Path

DOWNLOADS = Path(r"B:\demo\downloads")
NORMS = Path(r"B:\demo\Legal Consultation\data\norms\articles.jsonl")

# (前缀, 解析产物, 法律全名, 简称, 来源)
LAWS = [
    ("xfz", DOWNLOADS / "xfz_articles.json",
     "中华人民共和国消费者权益保护法", "消费者权益保护法",
     "中国人大网 2013-10-26 公布全文 "
     "http://www.npc.gov.cn/zgrdw/npc/xinwen/2013-10/26/content_1811773.htm"),
    ("spaq", DOWNLOADS / "spaq_articles.json",
     "中华人民共和国食品安全法", "食品安全法",
     "安徽省卫生健康委员会政务公开转载 2021 修正版全文 "
     "https://wjw.ah.gov.cn/public/7001/55723701.html"),
]


EFFECTIVE_RE = re.compile(r"本法自\s*(\d{4})\s*年\s*(\d{1,2})\s*月\s*(\d{1,2})\s*日起施行")


def _effective_from(arts: dict) -> str | None:
    """从**末条原文**提取施行日期，不凭记忆填。

    ⚠️ 拿到的是**基础版本**的施行日，不是最近一次修正案的：
       消保法末条写「自1994年1月1日起施行」（1993 年原始版），
       而 2013 年修正案的施行日是 2014-03-15；
       食品安全法末条写 2015-10-01，2021 年修正案另计。
       修正案是**单独的法律文件**，不会去改写被修正法律自己的条文，
       所以这里只能得到基础版本日期。**正式使用前需对照
       flk.npc.gov.cn 核实修正案的施行日。**
    """
    if not arts:
        return None
    last = arts[str(max(int(k) for k in arts))]
    m = EFFECTIVE_RE.search(last.get("text") or "")
    if not m:
        return None
    return f"{m.group(1)}-{int(m.group(2)):02d}-{int(m.group(3)):02d}"


def build_rows() -> list[dict]:
    rows: list[dict] = []
    for prefix, src, law, short, source in LAWS:
        arts = json.loads(src.read_text(encoding="utf-8"))
        eff = _effective_from(arts)
        print(f"  {law}: 施行日期（末条原文提取）= {eff}")
        for num_s, a in sorted(arts.items(), key=lambda kv: int(kv[0])):
            # tags 只由文档结构推出：章名 + 法律简称。见模块 docstring 的告警。
            # 章名要压掉全角/半角空白（「总 则」→「总则」），否则切词会碎。
            tags: list[str] = []
            for t in (a.get("zhang"), short):
                t = re.sub(r"\s+", "", t or "")
                if t and t not in tags:
                    tags.append(t)
            rows.append({
                "id": f"{prefix}_{num_s}",
                "law": law,
                "short": short,
                "no": a["no"],
                "text": a["text"],
                "num": int(num_s),
                "hierarchy": "法律",
                "status": "effective",
                "tags": tags,
                "effective_from": eff,
                "source": source,
                "charge": None,
                "related": [],
            })
    return rows


def main() -> None:
    apply = "--apply" in sys.argv
    new = build_rows()

    lines = NORMS.read_text(encoding="utf-8").splitlines()
    existing_ids = {json.loads(l)["id"] for l in lines
                    if l.strip() and not l.lstrip().startswith("#")}

    todo = [r for r in new if r["id"] not in existing_ids]
    skipped = len(new) - len(todo)
    print(f"待并入 {len(todo)} 条（已存在跳过 {skipped} 条）")
    for prefix, _, law, _, _ in LAWS:
        n = sum(1 for r in todo if r["id"].startswith(prefix + "_"))
        print(f"  {law}: {n} 条")
    print(f"  现有库 {len(existing_ids)} 条 → 并入后 {len(existing_ids) + len(todo)} 条")

    if not todo:
        print("没有新增，退出。")
        return

    print("\n抽样（确认条号↔内容对得上）：")
    for r in todo[:2] + todo[-2:]:
        print(f"  [{r['id']}] {r['no']} tags={r['tags']}")
        print(f"      {r['text'][:64]}")

    if not apply:
        print("\n（预演。加 --apply 才真写。）")
        return

    bak = NORMS.with_name(f"{NORMS.name}.bak-{len(existing_ids)}")
    shutil.copy2(NORMS, bak)
    print(f"\n已备份 → {bak.name}")

    # 注释行原样保留，JSON 行追加到末尾
    NORMS.write_text(
        "\n".join(lines + [json.dumps(r, ensure_ascii=False) for r in todo]) + "\n",
        encoding="utf-8",
    )
    print(f"已写入 {NORMS}（{len(existing_ids) + len(todo)} 条）")


if __name__ == "__main__":
    main()
