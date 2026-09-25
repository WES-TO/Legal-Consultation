r"""法律咨询分析服务（FastAPI）。

★ 设计原则：**零侵入**
   本文件不修改 `mvp/` 下任何代码，只做协议转换（HTTP ↔ 现有函数）。
   好处是可以随时回退 —— 拿掉 api.py，CLI（`python -m mvp.cli`）照样能跑。

   它和 CLI 是**同一套内核的两个入口**：CLI 打印到终端，这里返回 JSON/SSE。
   两边共用 `mvp.analyse` / `mvp.cli` 里的同一份逻辑，不存在两套实现。

运行：
    .\.venv\Scripts\python.exe -m uvicorn api:app --port 8000
    # 或直接
    .\.venv\Scripts\python.exe api.py

    ⚠️ 本机开着系统代理（mitmproxy 127.0.0.1:10090）时，pip/浏览器可能被拦。
       httpx 侧已经用 trust_env=False 绕开（见 mvp/llm.py），但**装依赖时**如果报
       "Could not find a version that satisfies the requirement ..."，
       那是 pip 走了代理 —— 关掉系统代理再装。
"""
from __future__ import annotations

import asyncio
import json
import re
import time
from dataclasses import asdict
from pathlib import Path
from typing import Any, Literal

from fastapi import FastAPI
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel, Field

from mvp import analyse as A
from mvp import cli, config, llm, modes
from mvp.norms import Retriever

app = FastAPI(title="法律咨询分析服务", version="1.0.0")

# --------------------------------------------------------------------------
# 全局单例
# --------------------------------------------------------------------------
_RETRIEVERS: dict[str, Retriever] = {}


def _retrievers() -> dict[str, Retriever]:
    """懒加载 + 缓存。两个库加起来 1777 条，构建 BM25 只要几十毫秒。"""
    if not _RETRIEVERS:
        for m in modes.all_modes():
            _RETRIEVERS[m.key] = Retriever(m.norms_file, tuning=m.tuning)
    return _RETRIEVERS


# ★ 并发闸门：780M 核显 + OLLAMA_NUM_PARALLEL=1，同时只允许一个推理。
#   这是全系统唯一的一处排队（Java 侧不再排），否则用户会收到两次 queued。
_GPU = asyncio.Semaphore(1)


# --------------------------------------------------------------------------
# 契约 DTO
# --------------------------------------------------------------------------
class AnalyseRequest(BaseModel):
    query: str = Field(..., min_length=1, description="用户的法律问题")
    mode: Literal["auto", "civil", "criminal", "procedure"] = "auto"
    model: str | None = Field(None, description="覆盖默认模型，如 qwen2.5:3b-instruct")
    seed: int | None = Field(None, description="采样种子（注意：带 JSON Schema 时无效，见 config.SEED）")
    save_report: bool = True


def _norm_dto(n, score: float | None = None) -> dict[str, Any]:
    d = asdict(n)
    if score is not None:
        d["score"] = round(score, 1)
    return d


def _pick_mode(query: str, requested: str):
    """复用 cli.py 里的判定逻辑 —— 不在这里重写一遍。

    CLI 和 HTTP 必须给出同样的模式判定，否则同一句话在两边结果不同。
    """
    forced = None if requested == "auto" else requested
    return cli._pick_mode(query, _retrievers(), forced)


def _not_covered(mode, retriever, top: float, thr: float) -> dict:
    """红线 2 的结构化表达。★ 这是"设计如此"，不是故障。

    被拒时必须让前端看到**差多少** —— 这是判断"该扩库还是该调门槛"的唯一依据。
    """
    return {
        "error": "NOT_COVERED",
        "message": "本系统的法条库未覆盖这个问题，因此拒绝作答。",
        "hint": "可查看候选条文与分数，判断是库缺条文还是门槛偏高",
        "detail": {
            "mode": mode.key,
            "top_score": round(top, 1),
            "threshold": thr,
            "gap": round(max(0.0, thr - top), 1),
            "areas": sorted({n.short for n in retriever.norms}),
            "norm_count": len(retriever.norms),
            "norm_file": str(mode.norms_file),
        },
    }


def _result_dto(res: A.Result, query: str, mode, decision,
                scored: list, report_file: str | None) -> dict:
    # ⚠️ Result 上没有"按 id 取条文"的方法，这里自己建索引。
    #   （原方案里写的是 res.retriever_get(i)，那个方法不存在）
    by_id = {n.id: n for n in res.hits}
    score_of = {n.id: s for n, s in scored}
    cited_ids = [i for i in (res.analysis.get("cited_ids") or []) if i in by_id]

    return {
        "query": query,
        "mode": mode.key,
        "mode_label": mode.label,
        "mode_reason": decision.reason if decision else "",
        "model": res.meta.get("model"),
        "meta": res.meta,
        "retrieved": [_norm_dto(n, s) for n, s in scored],
        "cited": [_norm_dto(by_id[i], score_of.get(i)) for i in cited_ids],
        "analysis": res.analysis,
        "verdict": {
            "passed": res.verdict.passed,
            "violations": res.verdict.violations,
            "summary": res.verdict.summary,
        },
        "rules": {
            "contradictions": [
                {**asdict(c), "must_disclose": c.must_disclose()}
                for c in res.rule_result.contradictions
            ],
            "to_prove": res.rule_result.to_prove,
            "unilateral": res.rule_result.unilateral,
        },
        "markdown": res.markdown,
        "report_file": report_file,
        "disclaimer": getattr(mode, "disclaimer", config.DISCLAIMER),
    }


# --------------------------------------------------------------------------
# 接口
# --------------------------------------------------------------------------
@app.get("/api/v1/health")
def health():
    """自身 + Ollama 的健康状态。上层网关可以聚合这个和它自己的。"""
    h = llm.health()
    rets = _retrievers()
    return {
        "ok": h["ok"],
        "ollama": {"ok": h["ok"], "host": config.OLLAMA_HOST,
                   "models": h["models"], "error": h["error"]},
        "norms": {k: {"count": len(r.norms), "threshold": r.tuning.min_relevance}
                  for k, r in rets.items()},
        "model": config.MODEL,
        "num_predict": config.NUM_PREDICT,
    }


@app.post("/api/v1/search")
def search(req: AnalyseRequest):
    """法条库探针。★ 对应 CLI 的 -Search：**不调模型**、秒回、免费。

    这是扩库和调门槛时的主力工具，也是前端"为什么被拒"页面的数据源。
    """
    mode, decision = _pick_mode(req.query, req.mode)
    r = _retrievers()[mode.key]
    scored = r.search_scored(req.query)
    thr = r.tuning.min_relevance
    top = scored[0][1] if scored else 0.0

    return {
        "query": req.query,
        "mode": mode.key,
        "mode_label": mode.label,
        "mode_reason": decision.reason,
        "threshold": thr,
        "top_score": round(top, 1),
        "gap": round(max(0.0, thr - top), 1),
        "passed": top >= thr,
        "loaded_count": len(r.norms),
        "areas": sorted({n.short for n in r.norms}),
        "norm_file": str(mode.norms_file),
        "candidates": [{**_norm_dto(n, s), "over_threshold": s >= thr}
                       for n, s in scored[:10]],
    }


@app.post("/api/v1/analyse")
async def analyse_sync(req: AnalyseRequest):
    """同步版，给脚本 / curl 用。前端请用 SSE 版。"""
    async with _GPU:
        mode, decision = _pick_mode(req.query, req.mode)
        r = _retrievers()[mode.key]
        scored = r.search_scored(req.query)
        thr = r.tuning.min_relevance
        top = scored[0][1] if scored else 0.0

        if top < thr:
            # ★ 用 JSONResponse 直接返回顶层 payload，不要用 HTTPException ——
            #   它会把内容包成 {"detail": {...}}，上层就得解一层嵌套，契约不对称。
            return JSONResponse(status_code=422,
                                content=_not_covered(mode, r, top, thr))

        try:
            res = await asyncio.to_thread(
                A.analyse, req.query, r, model=req.model, mode=mode, seed=req.seed)
        except llm.LLMError as e:
            return JSONResponse(status_code=503,
                                content={"error": "LLM_ERROR", "message": str(e)})

        path = None
        if req.save_report:
            path = await asyncio.to_thread(A.save, res, req.query, mode=mode)
        return _result_dto(res, req.query, mode, decision, scored,
                           Path(path).name if path else None)


@app.post("/api/v1/analyse/stream")
async def analyse_stream(req: AnalyseRequest):
    """★ 前端主接口：SSE 推**阶段**，不推 token。

    为什么推阶段不推 token：模型输出的是 JSON，逐字符推给用户看
    是一堆 '{"facts":[{"id":"A' 这样的垃圾。阶段进度才有信息量。
    """
    async def gen():
        def sse(event: str, data: dict) -> str:
            return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"

        async with _GPU:
            try:
                # ---- 1) 判定模式 ----
                mode, decision = _pick_mode(req.query, req.mode)
                yield sse("mode", {"mode": mode.key, "label": mode.label,
                                   "reason": decision.reason})

                # ---- 2) 检索 ----
                r = _retrievers()[mode.key]
                t0 = time.perf_counter()
                scored = r.search_scored(req.query)
                thr = r.tuning.min_relevance
                top = scored[0][1] if scored else 0.0
                passed = [n for n, s in scored if s >= thr]

                yield sse("retrieved", {
                    "count": len(passed),
                    "top_score": round(top, 1),
                    "threshold": thr,
                    "passed": bool(passed),
                    "elapsed_ms": round((time.perf_counter() - t0) * 1000, 1),
                    "top": [{"id": n.id, "no": n.no, "short": n.short,
                             "charge": n.charge, "score": round(s, 1)}
                            for n, s in scored[:8]],
                })

                # ★ 红线 2：门槛判定与 Retriever.search() 语义完全一致 ——
                #   最高分 < 门槛 ⇒ search() 必返回空 ⇒ 必然拒答。
                #   在这里提前判断，是为了能发结构化的 rejected 事件，
                #   而不是等 analyse() 抛异常再去解析错误文本。
                if not passed:
                    yield sse("rejected", _not_covered(mode, r, top, thr))
                    return

                # ---- 3) 调模型（阻塞几十秒，放线程池）----
                yield sse("generating", {
                    "model": req.model or config.MODEL,
                    "num_predict": config.NUM_PREDICT,
                })
                try:
                    res = await asyncio.to_thread(
                        A.analyse, req.query, r, model=req.model, mode=mode,
                        seed=req.seed)
                except llm.TruncatedError as e:
                    # 截断是"这一轮没收住"，不是"模型不会" —— 分开报
                    yield sse("error", {"error": "TRUNCATED_OUTPUT", "message": str(e)})
                    return

                # ---- 4) 落盘 ----
                yield sse("verifying", {})
                path = None
                if req.save_report:
                    path = await asyncio.to_thread(A.save, res, req.query, mode=mode)

                # ---- 5) 完成 ----
                yield sse("done", _result_dto(res, req.query, mode, decision,
                                              scored, Path(path).name if path else None))

            except llm.LLMError as e:
                yield sse("error", {"error": "LLM_ERROR", "message": str(e)})
            except Exception as e:                      # noqa: BLE001
                yield sse("error", {"error": "INTERNAL", "message": str(e)})

    return StreamingResponse(
        gen(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            # ★ 防止反向代理缓冲，否则事件会攒到最后一起发
            "X-Accel-Buffering": "no",
        },
    )


# --------------------------------------------------------------------------
# 历史记录：读已经落盘的报告
# --------------------------------------------------------------------------
# ★ 仍然坚持「零侵入」：只读 config.OUT 里的 .md 和 config.AUDIT_FILE，不碰 mvp/。
#
# 为什么列表读 audit.jsonl 而不是扫目录：
#   审计里每条都带结构化元数据（query / mode / model / confidence / passed /
#   charge），列表要能筛选、排序、显示状态；而 .md 只有正文。
#   两者是**一一对应**的 —— mvp/analyse.py 的 save() 同时写这两边。
#
# ⚠️ 但反过来不成立：审计里有记录、.md 却被删掉是可能的（人手动删、清理磁盘）。
#    所以列表必须校验文件真的还在，否则前端点进去就是 404。
#
# ⚠️ 文件名来自 URL，**必须当成不可信输入**。见 _report_path 的两道防线。

REPORT_NAME_RE = re.compile(r"^\d{8}-\d{6}\.md$")


def _report_path(name: str) -> Path | None:
    """把 URL 里的文件名解析成 out/ 下的真实路径。**过不了就返回 None。**

    两道防线缺一不可：
      1. 正则卡死 `YYYYMMDD-HHMMSS.md` 形状 —— 挡住 `../`、`%2f` 编码绕过、
         以及 `out/bench/xxx.md` 这种子目录穿透；
      2. `resolve()` 之后校验父目录就是 `config.OUT` —— 正则挡不住符号链接，
         这一步才是最终的边界。

    只做校验不抛异常，让调用方决定回 400 还是 404。
    """
    if not REPORT_NAME_RE.match(name or ""):
        return None
    p = (config.OUT / name).resolve()
    if p.parent != config.OUT.resolve():
        return None
    return p


def _report_exists(name: str) -> bool:
    p = _report_path(name)
    return p is not None and p.is_file()


def _audit_records() -> list[dict]:
    """读审计记录并**倒序**（append-only 文件，最新的在最后一行）。"""
    try:
        lines = config.AUDIT_FILE.read_text(encoding="utf-8").splitlines()
    except OSError:
        return []
    out: list[dict] = []
    for line in lines:
        line = line.strip()
        if not line:
            continue
        try:
            rec = json.loads(line)
        except json.JSONDecodeError:
            continue        # 写了一半的坏行不该让整个列表挂掉
        if rec.get("report"):
            out.append(rec)
    out.reverse()
    return out


@app.get("/api/v1/reports")
def list_reports(limit: int = 50, offset: int = 0, q: str = ""):
    """历史报告列表。新 → 旧排序；q 对咨询内容做子串过滤。"""
    recs = [r for r in _audit_records() if _report_exists(r["report"])]
    if q.strip():
        needle = q.strip().lower()
        recs = [r for r in recs if needle in (r.get("query") or "").lower()]

    limit = max(1, min(int(limit), 200))
    offset = max(0, int(offset))
    return {
        "total": len(recs),
        "offset": offset,
        "limit": limit,
        "items": [
            {
                "name": r["report"],
                "ts": r.get("ts"),
                "query": r.get("query"),
                "mode": r.get("mode"),
                "model": r.get("model"),
                "confidence": r.get("confidence"),
                "passed": r.get("passed"),
                "charge": r.get("charge"),
                "elapsed_s": r.get("elapsed_s"),
                # 列表里只需要知道"有没有被拦"，明细留给详情页
                "n_violations": len(r.get("violations") or []),
            }
            for r in recs[offset:offset + limit]
        ],
    }


@app.get("/api/v1/reports/{name}")
def get_report(name: str):
    """取一份历史报告的正文 + 它的审计元数据。"""
    p = _report_path(name)
    if p is None:
        # 不合法一律 400 —— 不要区分"格式不对"和"越界了"，
        # 那等于给探测者递情报
        return JSONResponse(status_code=400,
                            content={"message": "报告名不合法：只接受 out/ 下的 时间戳.md"})
    if not p.is_file():
        return JSONResponse(status_code=404,
                            content={"message": f"报告不存在：{name}"})
    try:
        md = p.read_text(encoding="utf-8")
    except OSError as e:
        return JSONResponse(status_code=500, content={"message": f"报告读不出来：{e}"})
    meta = next((r for r in _audit_records() if r.get("report") == name), None)
    return {"name": name, "markdown": md, "meta": meta}


if __name__ == "__main__":
    import uvicorn

    # 只绑 localhost：这个服务没有鉴权，不应该对外
    uvicorn.run(app, host="127.0.0.1", port=8000)
