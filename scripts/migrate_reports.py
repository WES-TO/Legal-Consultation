# -*- coding: utf-8 -*-
"""
迁移：把 out/*.md 正文 + logs/audit.jsonl 审计摘要导入 MySQL reports 表。

策略：
  · 一份报告一行，正文用 base64 编码后经 FROM_BASE64 入库（彻底避开引号/反斜杠转义）。
  · 归属：审计有 user 字段就取它；没有（改造前的旧报告）统一归 admin。
  · 已存在的 report_name 跳过（可重复运行，幂等）。
  · 生成的 SQL 写到 migrate_reports.sql，再由 mysql 客户端执行。

用法：python scripts/migrate_reports.py
      mysql -h 127.0.0.1 -u root -p < scripts/migrate_reports.sql
"""
import base64
import json
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
AUDIT = ROOT / "Legal Consultation" / "logs" / "audit.jsonl"
OUT = ROOT / "Legal Consultation" / "out"
SQL_OUT = Path(__file__).resolve().parent / "migrate_reports.sql"
DEFAULT_OWNER = "admin"


def sql_str(s):
    """转义 SQL 字符串字面量（用于普通短字段，正文走 base64）。"""
    if s is None:
        return "NULL"
    s = str(s).replace("\\", "\\\\").replace("'", "\\'").replace("\n", "\\n").replace("\r", "")
    return "'" + s + "'"


def b64(s):
    return base64.b64encode((s or "").encode("utf-8")).decode("ascii")


def main():
    # 读审计，按 report 名索引
    audit = {}
    for line in AUDIT.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            rec = json.loads(line)
        except Exception:
            continue
        name = rec.get("report")
        if name:
            audit[name] = rec

    # 收集所有报告文件（audit 里有的 + out 目录里多出来的）
    names = set(audit.keys())
    names |= {f.name for f in OUT.glob("*.md")}

    lines = [
        "-- 由 scripts/migrate_reports.py 生成，勿手工编辑",
        "USE legal_consultation;",
    ]
    inserted = 0
    for name in sorted(names):
        path = OUT / name
        if not path.is_file():
            continue
        rec = audit.get(name, {})
        owner = rec.get("user") or DEFAULT_OWNER
        markdown = path.read_text(encoding="utf-8", errors="replace")
        ts = rec.get("ts", "") or name[:-3].replace("-", " ")
        query = rec.get("query")
        violations = rec.get("violations") or []
        tags = json.dumps(rec.get("tags") or [], ensure_ascii=False)

        lines.append(
            "INSERT IGNORE INTO reports "
            "(report_name, owner, markdown, ts, query_text, mode, model, confidence, charge, "
            "passed, n_violations, elapsed_s, tags, updated_by) VALUES "
            "({name},{owner},FROM_BASE64('{md}'),{ts},{query},{mode},{model},{confidence},{charge},"
            "{passed},{nv},{elapsed},{tags},{by});".format(
                name=sql_str(name),
                owner=sql_str(owner),
                md=b64(markdown),
                ts=sql_str(ts),
                query=sql_str(query) if query else "NULL",
                mode=sql_str(rec.get("mode")),
                model=sql_str(rec.get("model")),
                confidence=sql_str(rec.get("confidence")),
                charge=sql_str(rec.get("charge")),
                passed=("1" if rec.get("passed") else "0") if rec.get("passed") is not None else "NULL",
                nv=len(violations),
                elapsed=rec.get("elapsed_s") if rec.get("elapsed_s") is not None else "NULL",
                tags=sql_str(tags),
                by=sql_str("migration"),
            )
        )
        inserted += 1

    SQL_OUT.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"生成 {inserted} 条 INSERT → {SQL_OUT}")
    print(f"默认归属（无 user 的旧报告）: {DEFAULT_OWNER}")


if __name__ == "__main__":
    main()
