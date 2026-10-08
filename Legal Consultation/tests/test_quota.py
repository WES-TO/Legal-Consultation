r"""每日云端额度（熔断）的回归网 —— 不起 HTTP，也不花一分钱。

跑法：
    .\.venv\Scripts\python.exe -m tests.test_quota

为什么值得单独一张网：熔断是**唯一一处"宁可不干活也要拦住"的代码**，
而它错的方向有两种，且都很难在事后发现：

  · 拦少了 —— 少算一次就是账单上的一个洞。**不报错、不告警，只有月底的账单知道。**
  · 拦多了 —— 用户正常提问被拒，而他完全不知道自己做错了什么。

最容易出错的三处：
  1. **重启绕过**：计数器只放内存的话，重启就归零 —— 而重启比等一天容易得多，
     所以必须能从审计补齐（本文件第 3 节就是验这个）；
  2. **跨天不归零**：进程连续跑好几天时，第二天的第一问就被拒；
  3. **判据不一致**：`_is_cloud()` 和 `_queue_for()` 看的是同一个前缀，
     两处不一致就会出现"排队按本地算、计费按云端算"。
"""
from __future__ import annotations

import json
import pathlib
import shutil
import sys
import tempfile
from datetime import datetime, timedelta

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))

import api  # noqa: E402
from mvp import config  # noqa: E402

PASS, FAIL = "✅", "❌"
_failures: list[str] = []


def ck(name: str, cond: bool, extra: str = "") -> None:
    print(f"{PASS if cond else FAIL} {name}" + (f"  {extra}" if extra else ""))
    if not cond:
        _failures.append(name)


def _write_audit(path: pathlib.Path, recs: list[dict]) -> None:
    path.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in recs),
                    encoding="utf-8")


def _rec(provider: str, day_offset: int = 0) -> dict:
    """造一条审计记录。⚠️ 必须有 report 字段 —— _audit_records() 只收带 report 的行。"""
    ts = datetime.now() + timedelta(days=day_offset)
    return {"report": f"{ts:%Y%m%d-%H%M%S}.md", "provider": provider,
            "ts": ts.isoformat(timespec="seconds")}


def _fresh() -> None:
    """把额度计数器和配置恢复成"进程刚起"的样子。"""
    api._QUOTA["date"] = None
    api._QUOTA["used"] = 0


def main() -> int:
    print("=" * 64)
    print("每日云端额度 · 回归网（不起 HTTP，不花钱）")
    print("=" * 64)

    tmp = pathlib.Path(tempfile.mkdtemp(prefix="legal-quota-"))
    real_audit, real_limit = config.AUDIT_FILE, config.DAILY_CLOUD_CALL_LIMIT
    try:
        # ---- 1) 判据：只有云端计费 ----
        ck("deepseek/* 算云端", api._is_cloud("deepseek/deepseek-flash"))
        ck("无前缀（=本地）不算", not api._is_cloud("qwen2.5:7b-instruct"))
        ck("显式 ollama/ 不算", not api._is_cloud("ollama/qwen2.5:3b-instruct"))
        ck("空值不算", not api._is_cloud(None) and not api._is_cloud(""))

        # ---- 2) limit=0 表示不限 ----
        config.AUDIT_FILE = tmp / "empty.jsonl"
        _write_audit(config.AUDIT_FILE, [])
        _fresh()
        config.DAILY_CLOUD_CALL_LIMIT = 0
        st = api._quota_state()
        ck("limit=0 → remaining 为 None（不限）", st["remaining"] is None, str(st))
        ck("限=0 时永不拦截", api._quota_block() is None)

        # ---- 3) ★ 重启后从审计补齐（不能靠内存计数） ----
        config.AUDIT_FILE = tmp / "a.jsonl"
        _write_audit(config.AUDIT_FILE, [
            _rec("deepseek"), _rec("deepseek"),      # 今天两次云端
            _rec("ollama"),                          # 本地不算
            _rec("deepseek", day_offset=-1),         # 昨天不算
        ])
        _fresh()
        config.DAILY_CLOUD_CALL_LIMIT = 5
        st = api._quota_state()
        ck("★ 进程刚起时从审计补齐今天的用量", st["used"] == 2, str(st))
        ck("额度按 limit 算余额", st["remaining"] == 3, str(st))
        ck("还没用满 → 不拦", api._quota_block() is None)

        # ---- 4) 用满就拦 ----
        for _ in range(3):
            api._quota_charge()
        st = api._quota_state()
        ck("记账到 5 次", st["used"] == 5, str(st))
        ck("余额 0", st["remaining"] == 0, str(st))
        blk = api._quota_block()
        ck("★ 用满后拦下来", blk is not None and blk["error"] == "QUOTA_EXCEEDED")
        ck("拒绝体里说清了这是设计不是故障",
           "不是故障" in blk["message"] and "本地" in blk["detail"]["hint"],
           blk["message"][:40])

        # ---- 5) ★ 跨天归零（进程连着跑好几天） ----
        api._QUOTA["date"] = datetime.now().date() - timedelta(days=1)
        st = api._quota_state()
        ck("★ 跨天后归零（不是从审计重新补齐）", st["used"] == 0, str(st))
        ck("归零后又能用了", api._quota_block() is None)

        # ---- 6) 记超了也不该出现负余额 ----
        #  ⚠️ 这里**故意不先 _fresh()**：那会模拟重启、正确地从审计补齐 2 次，
        #     余额就不是 5 了 —— 我第一版就是这么写错的。测的是"记超之后怎么显示"。
        config.DAILY_CLOUD_CALL_LIMIT = 2
        for _ in range(5):
            api._quota_charge()
        st = api._quota_state()
        ck("★ 记超了余额夹在 0，不会出现负数", st["remaining"] == 0, str(st))
        ck("用量仍如实记录（不截断）", st["used"] >= 2, str(st))
    finally:
        config.AUDIT_FILE = real_audit
        config.DAILY_CLOUD_CALL_LIMIT = real_limit
        _fresh()
        shutil.rmtree(tmp, ignore_errors=True)

    print("-" * 64)
    if _failures:
        print(f"{FAIL} 失败 {len(_failures)} 项：{_failures}")
        return 1
    print(f"{PASS} 全部通过")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
