r"""审计日志统计：把 `logs/audit.jsonl` 里的运行事实汇总成几行数字。

为什么需要这个：
    `analyse.py` 一直在往审计日志里写 `retried`（截断重试）、`violations`
    （校验不通过）、`elapsed_s`、`tok_per_s` 等字段，但**没人看过**。
    没有这双眼睛，几个问题就只能靠感觉回答：

      · "截断重试到底多频繁？" —— 原文档说 >30% 就该换模型或改提示词。
        得先知道现在是多少，才知道要不要动。
      · "校验闸门是不是经常不过？" —— 不通过的条数里，是模型的问题
        还是规则的问题？看 `violations` 的类型分布。
      · "7b 比 3b 慢多少、值不值？" —— 按模型分组比 `elapsed_s` 中位数。

    ⚠️ 这个脚本**只读日志、不调模型**，秒回。但它统计的是**历史运行**，
       样本量取决于你跑过多少次分析 —— 数字要连着 n 一起看。

用法：
    .\.venv\Scripts\python.exe -m tools.audit_stats
    .\.venv\Scripts\python.exe -m tools.audit_stats -Mode criminal
    .\.venv\Scripts\python.exe -m tools.audit_stats -Last 20
"""
from __future__ import annotations

import argparse
import collections
import json
import statistics
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from mvp import config  # noqa: E402

# 截断重试的警戒线：超过它说明该换模型或改提示词（原文档的判断，这里落实成数字）
RETRY_ALARM_RATIO = 0.30


def load_rows(path: Path) -> tuple[list[dict], int]:
    """返回 (有效记录, 坏行数)。坏行不抛异常 —— 审计日志是 append-only 的，
    进程被 kill 时最后一行可能是半截 JSON，那是**预期内**的，不该让统计挂掉。"""
    rows, bad = [], 0
    if not path.exists():
        return rows, 0
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            obj = json.loads(line)
        except json.JSONDecodeError:
            bad += 1
            continue
        if isinstance(obj, dict):
            rows.append(obj)
        else:
            bad += 1
    return rows, bad


def _median(xs: list[float]) -> float:
    return statistics.median(xs) if xs else 0.0


def report(rows: list[dict], bad: int, path: Path) -> None:
    n = len(rows)
    print(f"审计日志 {path}")
    print(f"有效记录 {n} 条" + (f"，跳过 {bad} 行坏 JSON（进程被中断时的半截行，正常）" if bad else ""))
    if not n:
        print("\n（还没有记录，先跑几次分析再来看）")
        return

    # ---- 截断重试 ----
    retried = [r for r in rows if r.get("retried")]
    ratio = len(retried) / n
    flag = "⚠️ 超过警戒线，该换模型或改提示词" if ratio > RETRY_ALARM_RATIO else "✅ 在警戒线内"
    print()
    print(f"截断重试  {len(retried)}/{n} = {ratio * 100:.1f}%   "
          f"（警戒线 {RETRY_ALARM_RATIO * 100:.0f}%）{flag}")

    # ---- 校验闸门 ----
    passed = sum(1 for r in rows if r.get("passed"))
    print(f"校验通过  {passed}/{n} = {passed / n * 100:.1f}%")
    vtypes = collections.Counter()
    for r in rows:
        for v in r.get("violations") or []:
            # violations 可能是 dict（带 code）也可能是字符串
            code = v.get("code") if isinstance(v, dict) else str(v)
            vtypes[code or "?"] += 1
    if vtypes:
        print("  告警类型分布：")
        for code, c in vtypes.most_common():
            print(f"    {c:4}  {code}")

    # ---- 拒答（检索没过门槛，没调模型）----
    # 这类记录 retrieved 为空 —— 正是 P1-1 里量的那件事在真实流量里的样子
    refused = sum(1 for r in rows if not (r.get("retrieved") or []))
    print(f"未过门槛   {refused}/{n} = {refused / n * 100:.1f}%")

    # ---- 按模型分组：速度 ----
    by_model: dict[str, list[float]] = collections.defaultdict(list)
    for r in rows:
        if r.get("elapsed_s"):
            by_model[str(r.get("model", "?"))].append(float(r["elapsed_s"]))
    if by_model:
        print()
        print("按模型（耗时中位数 / 条数）：")
        for m, xs in sorted(by_model.items(), key=lambda kv: _median(kv[1])):
            print(f"  {_median(xs):7.1f}s  n={len(xs):<4} {m}")

    # ---- 模式分布 ----
    modes_ = collections.Counter(str(r.get("mode", "?")) for r in rows)
    print()
    print("模式分布：" + "  ".join(f"{k}={v}" for k, v in modes_.most_common()))


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(prog="python -m tools.audit_stats")
    ap.add_argument("-File", "--file", dest="file", default=str(config.AUDIT_FILE))
    ap.add_argument("-Mode", "--mode", dest="mode", default=None,
                    choices=["civil", "criminal"], help="只看某个模式")
    ap.add_argument("-Last", "--last", dest="last", type=int, default=None,
                    help="只看最近 N 条（默认全部）")
    args = ap.parse_args(argv)

    rows, bad = load_rows(Path(args.file))
    if args.mode:
        rows = [r for r in rows if r.get("mode") == args.mode]
    if args.last:
        rows = rows[-args.last:]

    report(rows, bad, Path(args.file))


if __name__ == "__main__":
    main()
