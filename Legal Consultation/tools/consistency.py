r"""一致性度量：同一个案例跑 N 次，量出模型自身的波动幅度。

为什么需要这个：
    实测同一案例、同一提示词、temperature=0.1，三次跑出三种结论
    （过失致人死亡 / 交通肇事罪 / 过失致人死亡）。

    更麻烦的是，这个随机性**无法消除**：本机这套栈上（Ollama 0.34.2 +
    Vulkan/780M 核显），只要请求带 `format`（JSON Schema 语法约束），
    固定 seed、temperature=0 都换不来可复现的结果 ——
        固定 seed + temp=0.1 + 不截断 → 5 次 5 种
        固定 seed + temp=0   + 不截断 → 5 次 3 种
    去掉 format 后固定 seed 才能复现（所以问题出在语法约束解码路径）。

    既然单次结果不可复现，"改前跑一次 vs 改后跑一次"就永远分不清
    是改动生效还是采样噪声。唯一可行的办法是**比分布**：
    同一案例各跑 N 次，看填充率、判定分布、结论分布有没有真的移动。
    这个脚本就是干这个的。

用法：
    .\.venv\Scripts\python.exe -m tools.consistency
    .\.venv\Scripts\python.exe -m tools.consistency -Model qwen2.5:7b-instruct -N 5
    .\.venv\Scripts\python.exe -m tools.consistency -Q "自定义问题" -Mode criminal

输出：填充率 / 各要件判定分布 / 结论分布 / 校验通过率。
★ 是稳定项（N 次全一致），· 是波动项。
"""
from __future__ import annotations

import argparse
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from mvp import analyse as A  # noqa: E402
from mvp import config, modes  # noqa: E402
from mvp.norms import Retriever  # noqa: E402

# 两个默认案例：一个过失类、一个故意类。后者是控制组 ——
# 如果只有过失类判错，问题在「主观方面」；两类都飘，问题在更上层。
DEFAULT_CASES = [
    ("criminal", "甲开车在地下车库撞死睡觉的保洁阿姨，如何定性"),
    ("criminal", "乙深夜撬窗进入邻居家，偷走现金两万元，如何定性"),
]

ELEMENTS = ["犯罪主体", "犯罪客体", "主观方面", "客观方面"]


def _bar(dist: Counter, total: int) -> str:
    return "  ".join(f"{k or '(空)'}×{v}" for k, v in dist.most_common())


def _line(label: str, dist: Counter, total: int) -> str:
    """一致率 = 最多次数 / 总数。等于 1 就是 N 次全一致。"""
    if not dist:
        return f"  {label:<8} —"
    top = dist.most_common(1)[0][1]
    mark = "★" if top == total else "·"
    return f"  {mark} {label:<8} {top}/{total}  {_bar(dist, total)}"


def run_case(query: str, mode_key: str, *, model: str, runs: int,
             base_seed: int | None, watch: str | None = None,
             quiet: bool = False) -> None:
    m = modes.get(mode_key)
    r = Retriever(m.norms_file, tuning=m.tuning)

    records: list[dict] = []
    for i in range(runs):
        seed = None if base_seed is None else base_seed + i
        try:
            res = A.analyse(query, r, model=model, mode=m, seed=seed)
        except Exception as e:  # noqa: BLE001 —— 单次失败不该中断整轮度量
            records.append({"error": str(e), "seed": seed})
            if not quiet:
                print(f"    [{i + 1}/{runs}] seed={seed} 失败：{e}")
            continue
        els = {e.get("element"): e.get("met") for e in (res.analysis.get("elements") or [])}
        # 模型对**哪个条文**做要件判断，本身也是会变的。不记下来的话，
        # 罪名在两种之间跳就看不出来是「模型换了分析对象」还是「改了判定」。
        judged = sorted({e.get("norm_id") for e in (res.analysis.get("elements") or [])
                         if e.get("norm_id")})
        records.append({
            "seed": seed,
            "charge": (res.analysis.get("charge") or "").strip(),
            "conclusion": (res.analysis.get("conclusion") or "").strip(),
            "elements": els,
            "judged": tuple(judged),
            "asks": " / ".join(res.analysis.get("need_to_ask") or []),
            "passed": res.verdict.passed,
            "evidence": [n.id for n in res.hits],
            "elapsed_s": res.meta.get("elapsed_s"),
            "tok_per_s": res.meta.get("tok_per_s"),
        })
        if not quiet:
            print(f"    [{i + 1}/{runs}] seed={seed}  "
                  f"charge={(records[-1]['charge'] or '(空)')[:14]:<14} "
                  f"{records[-1]['elapsed_s']}s")

    ok = [x for x in records if "error" not in x]
    n = len(ok)
    print(f"\n  {'=' * 62}")
    print(f"  案例：{query}")
    print(f"  模型：{model}　模式：{m.label}　有效轮次：{n}/{runs}")
    print(f"  {'=' * 62}")

    if not n:
        for x in records:
            print(f"    ✗ seed={x['seed']} {x['error'][:100]}")
        return

    # 检索层是确定性的，先确认 N 次拿到的是同一批条文 ——
    # 否则下面的差异全是检索抖出来的，跟模型无关。
    ev = Counter(tuple(x["evidence"]) for x in ok)
    print(_line("检索集", ev, n) if len(ev) > 1 else f"  ★ 检索集     {n}/{n}  （确定性，N 次相同）")

    total = sum(int(x["tok_per_s"] or 0) for x in ok)
    avg_tok = total / n if n else 0
    avg_s = sum(float(x["elapsed_s"] or 0) for x in ok) / n if n else 0
    print(f"  ★ 速度       {avg_tok:.1f} tok/s　{avg_s:.0f}s/次")

    print(f"  ── 模型对哪个条文做要件判断 ──")
    print(_line("分析对象", Counter("、".join(x["judged"]) or "(未拆解)" for x in ok), n))

    print(f"\n  ── 罪名（charge 字段，由要件表推导）──")
    filled = sum(1 for x in ok if x["charge"])
    print(f"  {'★' if filled in (0, n) else '·'} 填充率     {filled}/{n}")
    if filled:
        print(_line("取值", Counter(x["charge"] for x in ok if x["charge"]), n))

    print(f"\n  ── 四要件判定 ──")
    for name in ELEMENTS:
        dist = Counter(x["elements"].get(name) for x in ok)
        print(_line(name, dist, n))

    print(f"\n  ── 追问（need_to_ask）──")
    print(_line("追问", Counter(x["asks"] for x in ok), n))

    print(f"\n  ── 结论 ──")
    print(_line("结论", Counter(x["conclusion"] for x in ok), n))

    passed = sum(1 for x in ok if x["passed"])
    print(f"\n  {'★' if passed in (0, n) else '·'} 校验通过率  {passed}/{n}")

    # 关键词命中率：用来量「某条提示词规则到底有没有被采纳」。
    # 光看一两次输出很容易被采样噪声骗过去，必须看 N 次的命中数。
    if watch:
        hits = sum(1 for x in ok if watch in (x["asks"] + x["conclusion"]))
        print(f"  {'★' if hits in (0, n) else '·'} 「{watch}」出现在追问或结论  {hits}/{n}")


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(
        prog="python -m tools.consistency",
        description="同一案例跑 N 次，量出模型自身的波动幅度",
    )
    ap.add_argument("-Q", "-Query", "--query", dest="query", default=None,
                    help="只测这一个问题（默认测内置的两个案例）")
    ap.add_argument("-Mode", "--mode", dest="mode", default="criminal",
                    choices=["auto", "civil", "criminal"],
                    help="配合 -Q 使用，默认 criminal")
    ap.add_argument("-Model", "--model", dest="model", default=config.MODEL)
    ap.add_argument("-N", "--runs", dest="runs", type=int, default=5)
    ap.add_argument("--base-seed", dest="base_seed", type=int, default=1000,
                    help="起始 seed，第 i 次用 base_seed+i；给负值则不固定 seed")
    ap.add_argument("-W", "--watch", dest="watch", default=None,
                    help="盯一个关键词，报告它在 N 次里出现在追问/结论中的次数"
                         "（用于验证某条提示词规则有没有被采纳）")
    args = ap.parse_args(argv)

    cases = ([(args.mode, args.query)] if args.query else DEFAULT_CASES)
    base_seed = None if args.base_seed < 0 else args.base_seed

    print(f"\n模型：{args.model}　每案例 {args.runs} 次　"
          f"seed：{'不固定' if base_seed is None else f'{base_seed}…{base_seed + args.runs - 1}'}")
    # 每轮实测耗时（780M 核显）：3b 约 21s，7b 约 46s。写死数字是为了让
    # "跑 N 次要多久"一眼可见 —— 这个脚本动辄几分钟，不该让人跑起来才知道。
    per_run = 21 if ":3b" in args.model else 46
    print(f"预计耗时：约 {args.runs * len(cases) * per_run / 60:.0f} 分钟（每轮约 {per_run}s）\n")

    for mode_key, query in cases:
        run_case(query, mode_key, model=args.model, runs=args.runs,
                 base_seed=base_seed, watch=args.watch)
        print()


if __name__ == "__main__":
    main()
