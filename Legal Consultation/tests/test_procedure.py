r"""程序档（《刑事诉讼法》）离线自检。不依赖 Ollama。

跑法：
    .\.venv\Scripts\python.exe -m tests.test_procedure

覆盖三层，缺一不可：
  1. **库本身**（308 条、`short` 不是"刑法"、没有 charge 字段）
  2. **检索与门槛**（真实程序提问过门槛、非程序提问被拦）
  3. **闭环**（渲染真的走 render_procedure 而不是掉进民事、模式判定路由正确）

⚠️ 第 1 层里那条 `short != "刑法"` 的断言看着琐碎，其实是最要紧的：
`verify.is_charge_name()` 用 `short == "刑法"` 判断罪名，一旦写错，
`derive_charge()` 就会从"取保候审的条件"里推导出罪名来 —— 纯属胡说，
而且**报告看起来一切正常**。
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from mvp import mode_detect, modes, render, rules, verify  # noqa: E402
from mvp.norms import Retriever  # noqa: E402

PASS, FAIL = "✅", "❌"
_failures: list[str] = []


def ck(name: str, cond: bool, extra: str = "") -> None:
    print(f"{PASS if cond else FAIL} {name}" + (f"  {extra}" if extra else ""))
    if not cond:
        _failures.append(name)


# 验收案例（清单 P1-4 点名的那条）
ACCEPT = "我哥被刑拘了能取保候审吗"

# 与 downloads/calibrate.py 的 PROC_INSCOPE / PROC_OUTSCOPE 对应。
# 这里精简成各 6 条，够锁住门槛；完整标定仍走 calibrate.py -Mode procedure。
INSCOPE = [
    "我哥被刑拘了能取保候审吗",
    "我弟弟被抓了，能不能保释出来",
    "人被关在看守所，要关多久",
    "请律师能不能会见",
    "检察院不起诉是什么意思",
    "什么情况下可以申请回避",
]
OUTSCOPE = [
    "夫妻共同财产怎么分",
    "甲抢劫乙怎么判",
    "偷东西会判几年",
    "同事抢注了我的商标怎么办",
    "公司股权转让需要什么手续",
    "房东不退押金",
]


def test_library(r: Retriever) -> None:
    """库本身的形状。"""
    ck("程序库条数 = 308（2018 修正后全量）", len(r.norms) == 308, f"{len(r.norms)} 条")

    shorts = {n.short for n in r.norms}
    ck("short 只有「刑事诉讼法」", shorts == {"刑事诉讼法"}, f"{shorts}")
    # ★ 最要紧的一条：写成"刑法"会让程序法条文被当成罪名条文
    ck("★ short 不是「刑法」（否则会被误判成带罪名）",
       "刑法" not in shorts)

    ids = [n.id for n in r.norms]
    ck("id 前缀统一为 xss_", all(i.startswith("xss_") for i in ids))
    ck("id 无重复", len(ids) == len(set(ids)))

    # 没有 charge —— 程序法不带罪名。带上会让 verify 那套罪名闸门误判。
    with_charge = [n.id for n in r.norms if getattr(n, "charge", None)]
    ck("没有条文带 charge 字段", not with_charge, f"{with_charge[:5]}")

    ck("verify.is_charge_name() 对程序条文一律 False",
       not any(verify.is_charge_name(n) for n in r.norms))

    # 条号连续 1~308（parse_xss.py 已补正过源站的一处笔误）
    nums = sorted(n.num for n in r.norms if n.num)
    ck("条号 1~308 连续无缺号", nums == list(range(1, 309)),
       f"{nums[0]}~{nums[-1]}" if nums else "空")

    # 关键条文要在库里 —— 没有它们这一档就没意义
    for want, kw in ((67, "取保候审"), (81, "逮捕"), (156, "侦查羁押期限")):
        n = next((x for x in r.norms if x.num == want), None)
        ck(f"第{want}条在库且含「{kw}」", bool(n) and kw in n.text)


def test_retrieval(r: Retriever) -> None:
    """验收 + 门槛双向有效。"""
    thr = r.tuning.min_relevance
    hits = r.search(ACCEPT)
    ck(f"★ 验收：「{ACCEPT}」过门槛", bool(hits), f"门槛 {thr}")
    if hits:
        ck("★ 验收：召回取保候审条文（67/68）",
           any(h.id in ("xss_67", "xss_68") for h in hits),
           f"{[h.id for h in hits[:4]]}")

    # 双向：只看"库外被拒"的话，谁把门槛调到天上都能过测试。
    rejected = [q for q in INSCOPE if not r.search(q)]
    ck("在库程序问题无被误拒", not rejected, f"{rejected}")

    leaked = [q for q in OUTSCOPE if r.search(q)]
    ck("非程序问题无被放过", not leaked, f"{leaked}")

    # 口语说法必须召得回 —— 这是这档词汇鸿沟最大的地方
    for q, want in (("我弟弟被抓了，能不能保释出来", "保释"),
                    ("人被关在看守所，要关多久", "关多久")):
        ck(f"口语「{want}」能召回", bool(r.search(q)))


def test_render_dispatch() -> None:
    """程序档必须走 render_procedure，不能掉进民事。"""
    m = modes.get("procedure")
    ck("模式已注册且 kind=procedure", m.kind == "procedure")

    stub = {
        "facts": [{"id": "A1", "text": "我哥被刑事拘留了", "aspect": "强制措施"}],
        "cited_ids": [],
        "elements": [],
        "stage": "侦查阶段",
        "authority": "公安机关",
        "deadlines": [],
        "issues": [],
        "conclusion": "可以向办案机关申请取保候审。",
        "need_to_ask": ["涉嫌什么罪名？"],
        "confidence": "中",
    }
    md = render.render(ACCEPT, stub, [], rules.analyse([]),
                       {"model": "stub", "elapsed_s": 0.0}, mode=m)
    ck("标题是「刑事诉讼程序意见」", md.startswith("# 刑事诉讼程序意见"))
    # 这几个只会出现在程序档 —— 民事/刑事报告里没有
    ck("含「程序阶段」", "程序阶段" in md)
    ck("含「法定条件分析」", "法定条件分析" in md)
    ck("含「相关期限」", "相关期限" in md)
    # 反向：不能出现民事那套节标题
    ck("不含民事节标题「要件涵摄」", "要件涵摄" not in md)
    ck("不含刑事节标题「四要件分析」", "四要件分析" not in md)
    ck("免责声明强调不承诺结果", "不预测" in md or "不承诺" in md)


def test_routing(civil: Retriever, criminal: Retriever, proc: Retriever) -> None:
    """模式判定：程序问题进 procedure，定罪问题**不被程序词抢走**。"""
    rets = {"civil": civil, "criminal": criminal, "procedure": proc}

    def decide(q):
        d = mode_detect.detect(q)
        return mode_detect.refine_by_retrieval(
            d, ok={k: bool(v.search(q)) for k, v in rets.items()})

    for q in ("我哥被刑拘了能取保候审吗", "请律师能不能会见",
              "检察院不起诉是什么意思"):
        ck(f"路由到 procedure：{q[:14]}", decide(q).mode == "procedure")

    # 实体优先：既有实体又有程序的问题，仍按刑事走
    for q in ("甲抢劫乙，怎么判", "他偷了我手机"):
        ck(f"路由到 criminal（不被程序词抢走）：{q[:12]}",
           decide(q).mode == "criminal")

    # 民事不受影响
    for q in ("房东不退押金", "离婚孩子抚养权怎么判"):
        ck(f"路由到 civil：{q[:12]}", decide(q).mode == "civil")


def main() -> int:
    print("=" * 64)
    print("程序档离线自检（《刑事诉讼法》，不依赖 Ollama）")
    print("=" * 64)

    m = modes.get("procedure")
    ck("法条库文件存在", m.norms_file.exists(), m.norms_file.name)
    ck("提示词文件存在", m.prompt_file.exists())
    ck("Schema 文件存在", m.schema_file.exists())

    # 门槛钉住自己的标定常量（2026-10-07）：**动门槛就必须动这一行**。
    # 程序档是 2026-10-07 修 BM25 重复词累加后**唯一没有重标**的一档 ——
    # 去重确实改了些分数（羁押期限 97.8 → 92.0），但决定断层的那两个极值
    # 前后完全一致（在库最低 14.0 回避 / 库外最高 6.2 股权），中点 10.1 ≈ 10.0。
    # 所以这条断言同时也是一份记录："这一档当时是特地为它复核过、结论是不用动的"。
    ck("程序门槛等于自己的标定常量 10.0",
       m.tuning.min_relevance == 10.0, f"{m.tuning.min_relevance}")

    proc = Retriever(m.norms_file, tuning=m.tuning)
    test_library(proc)
    test_retrieval(proc)

    civil = Retriever(modes.get("civil").norms_file,
                      tuning=modes.get("civil").tuning)
    criminal = Retriever(modes.get("criminal").norms_file,
                         tuning=modes.get("criminal").tuning)
    test_render_dispatch()
    test_routing(civil, criminal, proc)

    print("-" * 64)
    if _failures:
        print(f"{FAIL} 失败 {len(_failures)} 项：{_failures}")
        return 1
    print(f"{PASS} 全部通过")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
