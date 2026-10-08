r"""报告归属（user）的回归网 —— **不依赖 Ollama，也不碰真实的 out/ 与审计**。

跑法：
    .\.venv\Scripts\python.exe -m tests.test_ownership

为什么单开一个文件而不是并进 test_offline：
    归属这条链路的形状是「网关解出口令 → 写进转发体 → api.py 透传 → save() 落审计」，
    而它的**全部风险都集中在两个边界**上 ——
      · save() 那边：**没有归属时必须不写字段**，不能写成 null 或空串。
        写成 null 的话，网关的"无归属"判定（ReportController.visible）就得跟着改，
        而且旧记录的语义会从"改造前的报告"变成"归属人叫 null"。
      · api.py 那边：DTO 要真的接得住这个字段。DTO 上漏了的话，网关写得再对，
        pydantic 也会**静默丢掉**它（默认是 ignore 而非 forbid）—— 报告于是没归属，
        而日志上一切正常。

    这两条都不是检索层的事，塞进 test_offline 会让那个文件越来越像个杂物箱。
"""
from __future__ import annotations

import json
import shutil
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from mvp import analyse as A  # noqa: E402
from mvp import config, rules, verify  # noqa: E402

PASS, FAIL = "✅", "❌"
_failures: list[str] = []


def ck(name: str, cond: bool, extra: str = "") -> None:
    print(f"{PASS if cond else FAIL} {name}" + (f"  {extra}" if extra else ""))
    if not cond:
        _failures.append(name)


def _fake_result() -> A.Result:
    """save() 只按属性取值，不调用任何模型 —— 这里给一个形状正确的最小 Result。"""
    return A.Result(
        markdown="# 测试报告\n\n正文。\n",
        analysis={"cited_ids": [], "confidence": "中"},
        meta={"model": "test-model", "elapsed_s": 1.0, "seed": None, "retried": False},
        verdict=verify.Verdict(passed=True, violations=[]),
        hits=[],
        rule_result=rules.RuleResult(),
        limitation=None,
    )


def _audit_records() -> list[dict]:
    text = config.AUDIT_FILE.read_text(encoding="utf-8")
    return [json.loads(ln) for ln in text.splitlines() if ln.strip()]


def test_save_user_field(tmp: Path) -> None:
    """★ 归属的核心口径：**有值才写字段**。"""
    A.save(_fake_result(), "带归属的问题", stem="20261008-000001", user="张三")
    rec = _audit_records()[-1]
    ck("有归属时写入 user", rec.get("user") == "张三", repr(rec.get("user")))

    A.save(_fake_result(), "无归属的问题", stem="20261008-000002")
    rec = _audit_records()[-1]
    ck("★ 不给 user 时**字段不存在**（而不是 None / 空串）", "user" not in rec,
       f"键={sorted(rec)[:3]}…")

    A.save(_fake_result(), "空归属的问题", stem="20261008-000003", user="")
    rec = _audit_records()[-1]
    ck("空串归属同样不写字段", "user" not in rec, repr(rec.get("user", "<缺>")))

    ck("报告正文照常落盘", (config.OUT / "20261008-000001.md").is_file())
    ck("审计里 report 名字与文件一致",
       _audit_records()[-1]["report"] == "20261008-000003.md")


def test_save_keeps_existing_fields(tmp: Path) -> None:
    """加了归属不能把别的字段挤掉 —— save() 的其余部分是既有行为，别顺手改坏。"""
    A.save(_fake_result(), "回归问题", stem="20261008-000004", user="李四")
    rec = _audit_records()[-1]
    for k in ("ts", "query", "mode", "model", "confidence", "passed",
              "violations", "elapsed_s", "report"):
        ck(f"审计仍有 {k}", k in rec)
    ck("query 原样", rec["query"] == "回归问题")


def test_api_dto_accepts_user() -> None:
    """★ DTO 上漏了这个字段的话，网关写得再对也会被 pydantic 静默丢掉。"""
    from api import AnalyseRequest  # noqa: PLC0415  —— 放在函数里，避免导入即建 FastAPI app

    r = AnalyseRequest.model_validate({"query": "测试", "user": "张三"})
    ck("AnalyseRequest 接得住 user", r.user == "张三", repr(r.user))
    ck("不给 user 时是 None（= 不写审计字段）",
       AnalyseRequest.model_validate({"query": "测试"}).user is None)
    ck("user 允许为空串（网关闸门关着时不写）",
       AnalyseRequest.model_validate({"query": "测试", "user": ""}).user == "")


def main() -> int:
    print("=" * 64)
    print("报告归属 · 回归网（不依赖 Ollama，不碰真实 out/ 与审计）")
    print("=" * 64)

    tmp = Path(tempfile.mkdtemp(prefix="legal-ownership-"))
    out, logs = tmp / "out", tmp / "logs"
    out.mkdir(parents=True)
    logs.mkdir(parents=True)
    # ★ 同时改 OUT 和 AUDIT_FILE 两个模块属性 —— save() 是在调用时读 config.OUT /
    #   config.AUDIT_FILE 的，所以这样就能把整条落盘链路挪进临时目录。
    real_out, real_audit = config.OUT, config.AUDIT_FILE
    config.OUT, config.AUDIT_FILE = out, logs / "audit.jsonl"
    try:
        test_save_user_field(tmp)
        test_save_keeps_existing_fields(tmp)
        test_api_dto_accepts_user()
    finally:
        config.OUT, config.AUDIT_FILE = real_out, real_audit
        shutil.rmtree(tmp, ignore_errors=True)

    print("-" * 64)
    if _failures:
        print(f"{FAIL} 失败 {len(_failures)} 项：{_failures}")
        return 1
    print(f"{PASS} 全部通过")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
