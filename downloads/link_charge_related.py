# -*- coding: utf-8 -*-
"""给分则罪名声明它的前提性关联条文。

目前只一条：交通肇事罪（crim_133）→《道路交通安全法》第一百一十九条
（「道路」的法定定义）。没有这条声明，用户不提「道路」时该定义检索得 0 分，
永远进不了大前提 —— 而「不提道路」恰恰是最需要它的情形。

幂等：重复运行不会重复添加。

用法：
    .\\.venv\\Scripts\\python.exe ..\\downloads\\link_charge_related.py          # 预演
    .\\.venv\\Scripts\\python.exe ..\\downloads\\link_charge_related.py --apply  # 真写
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

LIB = Path(__file__).resolve().parent.parent / "Legal Consultation" / "data" / "norms" / "criminal.jsonl"

# 罪名条文 → 它依赖的前提性定义条文
LINKS = {
    "crim_133": ["traffic_119"],   # 交通肇事罪 →「道路」定义
}


def main() -> int:
    apply = "--apply" in sys.argv
    rows = [json.loads(l) for l in LIB.read_text(encoding="utf-8").splitlines() if l.strip()]
    ids = {r["id"] for r in rows}

    changed = 0
    for nid, rel in LINKS.items():
        row = next((r for r in rows if r["id"] == nid), None)
        if row is None:
            print(f"! {nid} 不在库里，跳过")
            continue
        for r in rel:
            if r not in ids:
                print(f"! {nid} 声明的关联条 {r} 不在库里，跳过")
                continue
        cur = list(row.get("related") or [])
        merged = cur + [r for r in rel if r not in cur]
        if merged == cur:
            print(f"= {nid} 已声明 {cur}，跳过（幂等）")
            continue
        print(f"+ {nid}【{row.get('charge')}】related: {cur} -> {merged}")
        row["related"] = merged
        changed += 1

    if not changed:
        print("\n没有需要改动的。")
        return 0

    if not apply:
        print(f"\n（预演模式，{changed} 条待改。加 --apply 真写）")
        return 0

    tmp = LIB.with_suffix(".jsonl.tmp")
    with tmp.open("w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    tmp.replace(LIB)
    print(f"\n已写入 {changed} 条，库仍为 {len(rows)} 条")
    return 0


if __name__ == "__main__":
    sys.exit(main())
