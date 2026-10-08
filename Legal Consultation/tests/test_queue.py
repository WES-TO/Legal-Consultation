r"""推理排队（GpuQueue / ETA）的回归网 —— 不需要 Ollama，也不起 HTTP 服务。

跑法：
    .\.venv\Scripts\python.exe -m tests.test_queue

为什么值得单独一张网：
    排队这件事**只在多人同时用时才出错**，而那正是没人盯着的时刻。两类故障都不会
    当场叫，只会表现为"偶尔卡死"：

    1. **许可凭空多一个**：排队中途客户端断了，若 done() 照样 release()，信号量就会出现
       两个许可 —— 两个推理同时跑，780M 核显被打爆。
    2. **计数漂移**：`ahead` 少减一次，之后每个人看到的"前面还有 N 人"都会虚高，
       而且**永远回不去**（进程不重启就不会归零）。

    ETA 那部分是另一回事：它只是个显示数字，但**错得离谱比不显示更糟**
       （说 181 秒实际 35 秒，用户会关页面或去点第二次）。所以估计量的选取也要钉住。
"""
from __future__ import annotations

import asyncio
import json
import shutil
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import api  # noqa: E402
from mvp import config  # noqa: E402

PASS, FAIL = "✅", "❌"
_failures: list[str] = []


def ck(name: str, cond: bool, extra: str = "") -> None:
    print(f"{PASS if cond else FAIL} {name}" + (f"  {extra}" if extra else ""))
    if not cond:
        _failures.append(name)


async def _would_block(coro, timeout: float = 0.2) -> bool:
    """这个协程会不会卡住？用来证否"闸门被同时占住两次"。"""
    try:
        await asyncio.wait_for(coro, timeout)
        return False
    except asyncio.TimeoutError:
        return True


async def test_ahead_is_exact() -> None:
    """★ ahead 必须精确等于"排在我前面的人"，且不能因为一次 await 就被别人插队。"""
    q = api.GpuQueue()
    t1, t2, t3 = q.enqueue(), q.enqueue(), q.enqueue()
    ck("第一个 ahead=0", t1.ahead == 0, str(t1.ahead))
    ck("第二个 ahead=1（前面那个还没占住闸门，也算）", t2.ahead == 1, str(t2.ahead))
    ck("第三个 ahead=2", t3.ahead == 2, str(t3.ahead))
    ck("三个人都在等", q.waiting == 3, str(q.waiting))

    await t1.wait()
    ck("t1 占住后 running=True", q.running)
    ck("t1 不再计入 waiting", q.waiting == 2, str(q.waiting))
    t1.done()
    ck("t1 交还后 running=False", not q.running)
    ck("t1 已注销", q.waiting == 2, str(q.waiting))

    t1.done()
    ck("★ done() 幂等：重复调用不改变计数", q.waiting == 2, str(q.waiting))

    t2.done()
    t3.done()
    ck("全部注销后归零", q.waiting == 0, str(q.waiting))


async def test_no_permit_leak_on_abort() -> None:
    """★ 本文件最重要的一条：**没占住闸门就 done()，绝不能 release**。

    客户端在排队期间关掉页面走的就是这条路（生成器被 close() → finally → done()）。
    若这里白 release 一次，信号量会多出一个许可，此后两个推理并行跑。
    """
    q = api.GpuQueue()
    holder = q.enqueue()
    await holder.wait()

    victim = q.enqueue()        # 排在 holder 后面
    victim.done()               # 从没拿到许可 —— 必须只注销登记

    ck("注销后等待数归零", q.waiting == 0, str(q.waiting))
    ck("闸门仍被 holder 占着", q.running)

    holder.done()
    ck("holder 交还后闸门空闲", not q.running)

    # 闸门必须是干净的：能拿到**恰好一次**，第二次必须等
    first = q.enqueue()
    await first.wait()
    ck("交还后能立刻拿到许可", first._acquired)
    second = q.enqueue()
    ck("★ 第二个人必须等 —— 许可没有凭空多出来",
       await _would_block(second.wait()))
    first.done()
    second.done()
    ck("收尾后归零", q.waiting == 0, str(q.waiting))


def _write_audit(root: Path, elapsed: list[float]) -> Path:
    """造一份审计。⚠️ 必须有 report 字段 —— _audit_records() 只收带 report 的行。"""
    f = root / "audit.jsonl"
    with f.open("w", encoding="utf-8") as fh:
        for i, e in enumerate(elapsed):
            fh.write(json.dumps({"report": f"20261008-{i:06d}.md", "elapsed_s": e},
                                ensure_ascii=False) + "\n")
    return f


def test_eta_estimator(tmp: Path) -> None:
    """★ 抗异常值：中位数，不是 EMA。"""
    real = config.AUDIT_FILE
    try:
        # 最近 20 条，末尾塞两个长文档的异常值 —— EMA 会被它们拽飞，中位数不会
        vals = [30.0] * 18 + [150.0, 150.0]
        config.AUDIT_FILE = _write_audit(tmp, vals)
        api._ETA_CACHE.update(at=0.0, value=None)
        got = api._per_request_seconds()
        ck("★ 异常值不改变估计（中位数 = 30，不是被拽到 60+）",
           abs(got - 30.0) < 0.01, f"{got:.1f}")

        # 只有 3 条时取这 3 条的中位数
        config.AUDIT_FILE = _write_audit(tmp, [10.0, 20.0, 60.0])
        api._ETA_CACHE.update(at=0.0, value=None)
        ck("样本少时也能估", abs(api._per_request_seconds() - 20.0) < 0.01,
           f"{api._per_request_seconds():.1f}")

        # 兜底值**不进缓存**：否则第一轮真实数据要等 TTL(5min) 才进得来
        config.AUDIT_FILE = _write_audit(tmp, [])
        api._ETA_CACHE.update(at=0.0, value=None)
        ck("无历史时给兜底值", api._per_request_seconds() == api._ETA_FALLBACK)

        config.AUDIT_FILE = _write_audit(tmp, [7.0])
        ck("★ 兜底值没被缓存 —— 下一轮真实数据立刻生效",
           abs(api._per_request_seconds() - 7.0) < 0.01,
           f"{api._per_request_seconds():.1f}")

        # 下限夹住：3b 的 8 秒、桩服务的 4.5 秒都不该让 ETA 掉到个位数以下
        config.AUDIT_FILE = _write_audit(tmp, [4.5])
        api._ETA_CACHE.update(at=0.0, value=None)
        ck("下限夹到 5.0s", api._per_request_seconds() == 5.0,
           f"{api._per_request_seconds():.1f}")
    finally:
        config.AUDIT_FILE = real
        api._ETA_CACHE.update(at=0.0, value=None)


def test_queued_payload(tmp: Path) -> None:
    """eta 口径：(ahead + 1) × 单次 —— 那个 +1 是**正在跑的那一次**。"""
    real = config.AUDIT_FILE
    try:
        config.AUDIT_FILE = _write_audit(tmp, [40.0])
        api._ETA_CACHE.update(at=0.0, value=None)
        p1 = api._queued_payload(1)
        ck("前面 1 人 → ETA 是两个单次（含正在跑的）", p1["eta_s"] == 80, str(p1["eta_s"]))
        p0 = api._queued_payload(0)
        ck("前面 0 人 → ETA 是**一个**单次，不是 0", p0["eta_s"] == 40, str(p0["eta_s"]))
        ck("payload 字段齐全",
           set(p0) == {"ahead", "waiting", "per_request_s", "eta_s"}, str(sorted(p0)))
    finally:
        config.AUDIT_FILE = real
        api._ETA_CACHE.update(at=0.0, value=None)


def main() -> int:
    print("=" * 64)
    print("推理排队 · 回归网（不需要 Ollama，不起 HTTP）")
    print("=" * 64)
    asyncio.run(test_ahead_is_exact())
    asyncio.run(test_no_permit_leak_on_abort())

    tmp = Path(tempfile.mkdtemp(prefix="legal-queue-"))
    try:
        test_eta_estimator(tmp)
        test_queued_payload(tmp)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    print("-" * 64)
    if _failures:
        print(f"{FAIL} 失败 {len(_failures)} 项：{_failures}")
        return 1
    print(f"{PASS} 全部通过")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
