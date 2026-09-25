"""把 procedure_criminal_articles.json 写成 data/norms/procedure_criminal.jsonl。

与 expand_criminal.py 的分工一致：parse_* 只管 HTML → JSON，
expand_* 管 JSON → 入库格式（加 id / tags / 元数据）。

⚠️⚠️ **`short` 必须写「刑事诉讼法」，绝不能写「刑法」。**
`verify.is_charge_name()` 用 `short == "刑法"` 判断"这条带不带罪名"，
写成"刑法"会让程序法条文被当成罪名条文，`derive_charge()` 随即
从"取保候审的条件"里推导出罪名来 —— 纯属胡说。
同理 `charge` 字段这里**一律不产出**。

tags 策略（与刑事库不同）：刑诉法没有罪名可抽，所以 tags 由两部分构成：
  · **结构**（编/章/节名）—— 自动，让"审判""强制措施"这类词能命中整章
  · **口语词** —— 人工补，只补高频且用户说法与法条用语差距大的那几十条。
    例：用户说"刑拘"，法条写"拘留"；说"保释"，法条写"取保候审"。
    这部分不能省 —— 刑事库那条经验（"撞死人" vs "违反交通运输管理法规"）
    在程序法上同样成立。

用法：python expand_procedure.py
输出：B:\\demo\\Legal Consultation\\data\\norms\\procedure_criminal.jsonl
"""
from __future__ import annotations

import json
from pathlib import Path

SRC = Path(r"B:\demo\downloads\procedure_criminal_articles.json")
OUT = Path(r"B:\demo\Legal Consultation\data\norms\procedure_criminal.jsonl")

LAW = "中华人民共和国刑事诉讼法"
SHORT = "刑事诉讼法"          # ⚠️ 不能写"刑法"，见模块 docstring
SOURCE = "甘肃省人民检察院刊载《中华人民共和国刑事诉讼法》（2018年修正）"
EFFECTIVE = "2018-10-26"

# 高频条文的人工口语词。**只补用户说法与法条用语差距大的**，不追求全覆盖 ——
# 补多了会给无关查询制造高分噪声（见 config.py 里"车祸"那条的教训）。
SPOKEN: dict[int, list[str]] = {
    15:  ["认罪认罚", "坦白从宽", "自愿认罪"],
    33:  ["辩护人", "请律师", "委托律师", "法律援助"],
    34:  ["法律援助", "请不起律师"],
    50:  ["非法证据", "刑讯逼供", "打出来的口供", "证据排除"],
    54:  ["取保候审", "不能刑讯逼供"],
    67:  ["取保候审", "保释", "交保证金", "把人保出来", "取保"],
    68:  ["取保候审保证金", "保证人"],
    69:  ["保证人"],
    70:  ["保证金"],
    71:  ["保证人", "罚款"],
    79:  ["取保候审期限", "保多久", "取保多长时间"],
    80:  ["逮捕", "批捕", "抓人"],
    81:  ["逮捕条件", "有社会危险性", "会不会放出来"],
    82:  ["拘留", "刑拘", "刑事拘留", "被抓"],
    83:  ["拘留期限", "拘留几天", "刑拘多久"],
    84:  ["拘留", "提请批捕", "延长拘留"],
    85:  ["拘留通知家属", "为什么不通知家属", "通知家里"],
    86:  ["逮捕审查", "批捕程序"],
    87:  ["批捕期限"],
    89:  ["提请批捕期限"],
    90:  ["检察院批捕"],
    91:  ["逮捕执行"],
    93:  ["羁押必要性审查", "不需要继续关着"],
    95:  ["申请变更强制措施", "申请取保"],
    96:  ["羁押期限", "关多久"],
    97:  ["申请变更强制措施", "解除强制措施"],
    98:  ["羁押期限届满"],
    99:  ["申请变更强制措施", "超期羁押"],
    101: ["侦查终结"],
    106: ["期间", "期限怎么算"],
    138: ["侦查", "侦查期限"],
    156: ["侦查羁押期限", "关多久"],
    169: ["审查起诉", "不起诉"],
    170: ["退回补充侦查", "补侦"],
    172: ["提起公诉"],
    173: ["不起诉"],
    177: ["不起诉决定", "酌定不起诉"],
    186: ["开庭", "法庭调查"],
    195: ["休庭", "延期审理"],
    200: ["判决", "宣判"],
    202: ["审理期限", "审多久"],
    211: ["简易程序"],
    222: ["速裁程序"],
    225: ["上诉", "二审"],
    227: ["抗诉"],
    241: ["申诉", "再审"],
    249: ["死刑复核"],
    288: ["刑事和解", "私了", "和解"],
    290: ["刑事和解"],
}

_STRUCT_KEYS = ("book", "chapter", "section")


def build_tags(a: dict) -> list[str]:
    tags: list[str] = []
    for k in _STRUCT_KEYS:
        v = (a.get(k) or "").strip()
        if not v:
            continue
        # 只留标题本身，不要"第三编"这种前缀 —— 检索时它没有区分度
        tags.append(v)
    for w in SPOKEN.get(a.get("num") or -1, []):
        if w not in tags:
            tags.append(w)
    return tags


def main() -> None:
    arts = json.loads(SRC.read_text(encoding="utf-8"))
    lines = [
        "# 刑事程序法条库：《中华人民共和国刑事诉讼法》（2018 年修正，共 308 条）。",
        "# 单独一个库，**不并入 criminal.jsonl** —— 实体法（刑法）与程序法（刑诉法）",
        "# 回答的问题根本不同：前者问「构成什么罪」，后者问「程序上怎么办」。",
        "#",
        "# ⚠️ short 是「刑事诉讼法」而不是「刑法」：verify.is_charge_name() 靠",
        "#    short == \"刑法\" 判断罪名，写成「刑法」会让程序法条文被误判成带罪名。",
        "#",
        "# 来源：甘肃省人民检察院刊载的 2018 年修正全文，由 downloads/parse_xss.py 解析。",
        "# ⚠️ 解析时发现源站一处笔误（把「第三百零一条」写成「第二百零一条」），",
        "#    已在 parse_xss.py 里按条序补正并留了记录。",
        "# 格式：每行一条 JSON（UTF-8 无 BOM），空行与 # 开头的行会被忽略。",
    ]
    for a in arts:
        num = a.get("num")
        if not num:
            continue
        rec = {
            "id": f"xss_{num}",
            "law": LAW,
            "short": SHORT,
            "no": a["no"],
            "num": num,
            "text": a["text"],
            "hierarchy": "法律",
            "status": "effective",
            "tags": build_tags(a),
            "effective_from": EFFECTIVE,
            "source": SOURCE,
        }
        lines.append(json.dumps(rec, ensure_ascii=False))

    OUT.write_text("\n".join(lines) + "\n", encoding="utf-8")
    n_tagged = sum(1 for a in arts if SPOKEN.get(a.get("num") or -1))
    print(f"写入 {OUT}")
    print(f"  条文 {len(arts)} 条，其中人工补口语词的 {n_tagged} 条")
    print(f"  id 前缀 xss_，short = {SHORT}")
    # 自检：绝不能出现"刑法"这个 short
    bad = [a["num"] for a in arts if SHORT == "刑法"]
    print(f"  short 误写成「刑法」的：{bad or '无 ✓'}")


if __name__ == "__main__":
    main()
