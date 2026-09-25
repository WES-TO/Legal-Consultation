"""检索探针：只跑检索、不调模型，秒回。

用途是回答一个和"答得对不对"完全不同的问题：**这批问题有多少条根本进不了库。**
最高分 < 门槛 ⇒ `Retriever.search()` 必返回空 ⇒ 一定拒答，模型再强也没用。
扩库之前先用它量一遍，比跑 50 份完整报告快几百倍。

    .\\.venv\\Scripts\\python.exe -m tools.probe
    .\\.venv\\Scripts\\python.exe -m tools.probe -File tools/cases_civil50.json -Only-new
    .\\.venv\\Scripts\\python.exe -m tools.probe -Start 16 -End 50 -Show 5
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from mvp import modes  # noqa: E402
from mvp.norms import Retriever  # noqa: E402

HERE = Path(__file__).resolve().parent


def load_cases(path: Path) -> list[dict]:
    data = json.loads(path.read_text(encoding="utf-8"))
    return data["cases"] if isinstance(data, dict) else data


def eval_targets(r, kind: str, cases: dict[str, str], thr: float, top_k: int) -> None:
    """用 tools/eval_norms.json 量『正确条文有没有**进入模型看到的清单**』。

    ⚠️ 判据是 `r.search()` 的输出，不是 `search_scored()` 的名次。
    这个区别在 2026-09-24 踩过一次：融合写在 `search()` 里，而尺子量的是
    `search_scored()`（纯 BM25），于是开启向量路之后**尺子读数纹丝不动** ——
    差点得出"融合没用"的结论。**必须量模型实际看到的东西。**

    两个梯度：
      · 注入命中 —— 正确条文进了提示词清单，模型**有机会**用对
      · 库外拒答 —— `search()` 返回空，整题不给结论
    """
    path = HERE / "eval_norms.json"
    if not path.exists():
        print(f"（没有 {path.name}，跳过精度评估）")
        return
    targets = json.loads(path.read_text(encoding="utf-8")).get(kind) or {}
    if not targets:
        print(f"（{path.name} 里没有 {kind} 的映射，跳过）")
        return

    rows, refused = [], []
    for cid, spec in targets.items():
        q = cases.get(cid)
        if not q:
            continue
        injected = r.search(q)
        if not injected:
            refused.append(cid)
            rows.append((cid, spec["ids"], None, None))
            continue
        ids = [n.id for n in injected]
        pos = next((i + 1 for i, i2 in enumerate(ids) if i2 in spec["ids"]), None)
        # 同时记下纯 BM25 的名次，用来判断"这一条是谁找到的"
        bs = r.search_scored(q, k=10 ** 6)
        brank = next((i + 1 for i, (n, _) in enumerate(bs) if n.id in spec["ids"]), None)
        rows.append((cid, spec["ids"], pos, brank))

    hit = [x for x in rows if x[2]]
    print()
    print(f"── 注入精度（正确条文有没有进入模型看到的清单，TOP_K={top_k}）──")
    for cid, ids, pos, brank in sorted(rows, key=lambda x: (x[2] or 10 ** 6)):
        if pos is None and brank is None:
            print(f"  {cid:5} {'✗库外拒答':10} —            （BM25 零召回）")
        elif pos is None:
            print(f"  {cid:5} {'✗未注入':10} —            正确条文 {ids[0]}（BM25 排第 {brank}）")
        else:
            who = "向量找回" if (brank is None or brank > top_k) else ""
            print(f"  {cid:5} {'✅注入第':10}{pos:>2} 条   {ids[0]}  {who}")
    n = len(rows)
    print(f"  注入命中 {len(hit)}/{n}   库外拒答 {len(refused)}/{n}")


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(prog="python -m tools.probe")
    ap.add_argument("-File", "--file", dest="file",
                    default=str(HERE / "cases_civil50.json"))
    ap.add_argument("-Kind", "--kind", dest="kind", default="civil",
                    choices=["civil", "criminal"])
    ap.add_argument("-Start", "--start", dest="start", type=int, default=1)
    ap.add_argument("-End", "--end", dest="end", type=int, default=10 ** 6)
    ap.add_argument("-Show", "--show", dest="show", type=int, default=3,
                    help="每条列出前 N 个命中条文")
    ap.add_argument("-Threshold", "--threshold", dest="threshold",
                    type=float, default=None, help="覆盖模式自带门槛")
    ap.add_argument("-Json", "--json", dest="json", default=None)
    ap.add_argument("-Eval", "--eval", dest="do_eval", action="store_true",
                    help="另外用 tools/eval_norms.json 量「正确条文有没有排进 TOP_K」")
    args = ap.parse_args(argv)

    mode = modes.get(args.kind)
    r = Retriever(mode.norms_file, tuning=mode.tuning)
    thr = args.threshold if args.threshold is not None else mode.tuning.min_relevance

    cases = [c for c in load_cases(Path(args.file))
             if args.start <= int(c["id"][1:]) <= args.end]

    print(f"模式 {mode.label}   门槛 {thr}   共 {len(cases)} 条   "
          f"库 {mode.norms_file.name}")
    print(f"{'编号':<6}{'最高分':>8}{'倍门槛':>7}  {'判定':<6}命中条文")
    print("-" * 78)

    rows, missed = [], []
    for c in cases:
        scored = r.search_scored(c["question"], k=max(args.show, mode.tuning.top_k))
        top = scored[0][1] if scored else 0.0
        ok = top >= thr
        ratio = top / thr if thr else 0.0
        hits = "  ".join(f"{n.id}({s:.0f})" for n, s in scored[:args.show])
        print(f"{c['id']:<6}{top:>8.1f}{ratio:>7.2f}  "
              f"{'进库' if ok else '库外':<6}{hits}")
        rows.append({
            "id": c["id"], "question": c["question"],
            "top_score": round(top, 2), "ratio": round(ratio, 3),
            "in_library": ok, "threshold": thr,
            "hits": [{"norm_id": n.id, "score": round(s, 2),
                      "cite": n.cite(), "text": n.text[:60]}
                     for n, s in scored[:args.show]],
        })
        if not ok:
            missed.append((c["id"], top, ratio))

    print("-" * 78)
    n_ok = sum(1 for x in rows if x["in_library"])
    print(f"进库 {n_ok}/{len(rows)}   库外 {len(missed)}")
    if missed:
        worst = sorted(missed, key=lambda x: x[2])[:8]
        print("最远的是：" + "  ".join(f"{i}({r_:.2f}x)" for i, _, r_ in worst))

    if args.json:
        p = Path(args.json)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf-8")
        print(f"明细写入 {p}")

    if args.do_eval:
        # 用**全量**题目做精度评估，不受 -Start/-End 影响
        all_q = {c["id"]: c["question"] for c in load_cases(Path(args.file))}
        eval_targets(r, args.kind, all_q, thr, mode.tuning.top_k)


if __name__ == "__main__":
    main()
