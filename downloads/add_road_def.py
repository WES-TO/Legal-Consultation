# -*- coding: utf-8 -*-
"""把《道路交通安全法》第一百一十九条（「道路」的法定定义）补进刑事库。

为什么需要它：车库案的胜负手是「地下车库算不算道路」（交通肇事罪的成立前提），
而模型 8/8 次都没碰这个问题。提示词层面两版规则都拧不出结果
（详见《法律咨询项目-明天接着问.md》第 3 节），于是走项目既有的解法：扩库，
让定义进入【可选法条】，模型有依据可判。

原文来源（用户核验后提供）：
    临泽县鸭暖镇人民政府 政务公开《中华人民共和国道路交通安全法》（八）
    索引号 620723008/2024-00186，生成日期 2024-02-19

本脚本幂等：id 已存在就不重复写入。

用法：
    .\\.venv\\Scripts\\python.exe ..\\downloads\\add_road_def.py          # 预演，不写
    .\\.venv\\Scripts\\python.exe ..\\downloads\\add_road_def.py --apply  # 真写
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent / "Legal Consultation"
LIB = ROOT / "data" / "norms" / "criminal.jsonl"

# id 里不能带 "."：test_library 用 "." in id 识别「之一」条文。
# num 给 119 只是为了排序展示，is_charge_name 还有 short=="刑法" 把关，
# 不会被误当成罪名。
NEW_NORM = {
    "id": "traffic_119",
    "law": "中华人民共和国道路交通安全法",
    "short": "道路交通安全法",
    "no": "第一百一十九条",
    "num": 119,
    "text": (
        "本法中下列用语的含义："
        "（一）“道路”，是指公路、城市道路和虽在单位管辖范围但允许社会机动车通行的地方，"
        "包括广场、公共停车场等用于公众通行的场所。"
        "（二）“车辆”，是指机动车和非机动车。"
        "（三）“机动车”，是指以动力装置驱动或者牵引，上道路行驶的供人员乘用或者"
        "用于运送物品以及进行工程专项作业的轮式车辆。"
        "（四）“非机动车”，是指以人力或者畜力驱动，上道路行驶的交通工具，"
        "以及虽有动力装置驱动但设计最高时速、空车质量、外形尺寸符合有关国家标准的"
        "残疾人机动轮椅车、电动自行车等交通工具。"
        "（五）“交通事故”，是指车辆在道路上因过错或者意外造成的人身伤亡或者财产损失的事件。"
    ),
    "hierarchy": "法律",
    "status": "effective",
    "tags": ["道路定义"],
    "effective_from": "2004-05-01",
    "source": (
        "临泽县鸭暖镇人民政府 政务公开《中华人民共和国道路交通安全法》（八），"
        "索引号 620723008/2024-00186，2024-02-19"
    ),
    # 不是罪名，只是条文标签 —— 与刑法总则那些【犯罪故意】同类。
    # is_charge_name() 靠 short != "刑法" 挡住它，不会被填进 charge。
    "charge": "道路定义",
}


def main() -> int:
    apply = "--apply" in sys.argv

    if not LIB.exists():
        print(f"✗ 法条库不存在：{LIB}")
        return 1

    rows = [json.loads(l) for l in LIB.read_text(encoding="utf-8").splitlines() if l.strip()]
    print(f"现有 {len(rows)} 条")

    if any(r.get("id") == NEW_NORM["id"] for r in rows):
        print(f"· {NEW_NORM['id']} 已存在，跳过（幂等）")
        return 0

    print(f"\n将追加：")
    print(f"  id      {NEW_NORM['id']}")
    print(f"  short   {NEW_NORM['short']}")
    print(f"  no      {NEW_NORM['no']}")
    print(f"  charge  {NEW_NORM['charge']}  （非罪名，不会被 is_charge_name 采纳）")
    print(f"  source  {NEW_NORM['source']}")
    print(f"  正文前 60 字：{NEW_NORM['text'][:60]}…")

    if not apply:
        print("\n（预演模式，未写入。加 --apply 真写）")
        return 0

    with LIB.open("a", encoding="utf-8") as f:
        f.write(json.dumps(NEW_NORM, ensure_ascii=False) + "\n")

    after = [json.loads(l) for l in LIB.read_text(encoding="utf-8").splitlines() if l.strip()]
    print(f"\n✓ 已写入，库：{len(rows)} → {len(after)} 条")
    return 0


if __name__ == "__main__":
    sys.exit(main())
