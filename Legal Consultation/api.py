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
import base64
import binascii
import json
import os
import re
import statistics
import tempfile
import time
from dataclasses import asdict
from datetime import datetime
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


# --------------------------------------------------------------------------
# ★ 并发闸门：780M 核显 + OLLAMA_NUM_PARALLEL=1，同时只允许一个推理。
#   这是全系统唯一的一处排队（Java 侧不再排），否则用户会收到两次 queued。
# --------------------------------------------------------------------------
class _Ticket:
    """一次排队的凭据。**必须放在 try/finally 里 done()。**

    为什么要一个对象而不是直接 `async with semaphore`：
        `async with` 在**进入时**阻塞，而我们要在"已经知道要等"和"真的开始等"
        之间 yield 一个 `queued` 事件出去 —— 那中间恰好需要一个 await 点。
        拆开之后，客户端在这个 await 点上断开（GeneratorExit）就成了必须处理的路径。

    ⚠️ `done()` **只在真的占住过闸门时才 release**。排队中途断开却照样 release 的话，
       信号量会凭空多出一个许可 —— 两个推理同时跑，780M 核显直接被打爆，
       而且症状是"偶尔卡死"，极难查。
    """

    __slots__ = ("ahead", "_q", "_acquired", "_closed")

    def __init__(self, q: "GpuQueue", ahead: int) -> None:
        self.ahead = ahead
        self._q = q
        self._acquired = False
        self._closed = False

    async def wait(self) -> None:
        """等轮到自己。**只有这一句正常返回才算占住了闸门。**

        被取消时 asyncio 的 Semaphore 会把许可转交给下一个等待者
        （Python 3.12+ 的 `acquire` 在 CancelledError 里显式 `_wake_up_next()`），
        所以这里 `_acquired` 保持 False 是对的 —— 我们没拿到。
        """
        await self._q._sem.acquire()
        self._acquired = True

    def done(self) -> None:
        """幂等。注销登记，占住过的话再交还闸门。"""
        if self._closed:
            return
        self._closed = True
        self._q._waiting -= 1
        if self._acquired:
            self._q._sem.release()


class GpuQueue:
    """同时只允许一个推理，但**"在等"这件事必须看得见**。

    为什么不能只留一个 `asyncio.Semaphore(1)`：`acquire()` 一旦阻塞，SSE 生成器就停在
    那一行，前端在整段排队期间**收不到任何事件** —— 这不是"没显示排队"，是
    "没东西可显示"。用户看到的是"点了没反应"，四十几秒后又全部一起冒出来。
    所以"进队列"和"等队列"被拆成了两步，中间留出一次 yield。

    ⚠️ 全系统**只有这一处排队**。Java 网关侧刻意不排 —— 两边都排的话用户会收到
    两次"排队中"，而且两个计数器各说各话。
    """

    def __init__(self) -> None:
        self._sem = asyncio.Semaphore(1)
        # 已登记、尚未 done() 的人 —— **含正在跑的那个**。
        # 含进去是有意的：`ahead = _waiting` 于是在任何时刻都精确等于
        # "排在我前面的人"，包括"前面那个正在跑"（见 enqueue 的注释）。
        self._waiting = 0

    @property
    def running(self) -> bool:
        return self._sem.locked()

    @property
    def waiting(self) -> int:
        """正在等的人（**不含**正在跑的那个）。"""
        return max(0, self._waiting - (1 if self._sem.locked() else 0))

    def enqueue(self) -> _Ticket:
        """登记排队，**同步、不阻塞**。返回的凭据里带着"前面还有几个人"。

        `ahead` 必须在这一句里算完 —— 中间只要有一个 await，别的请求就能插进来，
        于是两个人拿到同一个 ahead，ETA 也就跟着错。
        """
        ahead = self._waiting
        self._waiting += 1
        return _Ticket(self, ahead)


_GPU = GpuQueue()


class _NoQueue:
    """云端请求用的"不排队"凭据 —— 形状与 `_Ticket` 一样，调用处不必分叉。

    ★ 为什么云端**不能**共用 GPU 队列：那个队列的存在理由是硬件
      （780M 一次只能跑一个推理）。云端没有这个限制（官方账号级并发
      flash 2500 / pro 500）。让它一起排的话，用户花了钱买到的速度
      会原封不动被本地那 46 秒吃掉 —— 而且他看不到原因，只会觉得"云端也这么慢"。

    ⚠️ 已知的边界：云端失败**回落到本地**时，这次推理没有经过 GPU 队列，
      可能与另一个本地请求同时跑（核显会变慢，但不会出错）。
      要把这条也堵上，得让回落路径反过来去排队，而那要求 mvp/ 知道
      网关层的排队机制 —— 代价大于收益。这里记下来，别当成 bug 查。
    """

    ahead = 0

    def enqueue(self) -> "_NoQueue":
        """与 `GpuQueue.enqueue()` 同名同形 —— 调用处因此**不用为云端分叉**。

        ⚠️ 这个方法不能少：调用处写的是 `_queue_for(req.model).enqueue()`，
        少了它就变成 AttributeError，而它在**生成器进入 try 之前**执行，
        于是异常直接冲出 SSE 生成器 —— 前端看到的是流莫名中断，
        连一个 error 事件都没有。这个坑是跑端到端时才暴露的。
        """
        return self

    async def wait(self) -> None:
        return None

    def done(self) -> None:
        return None


_NO_QUEUE = _NoQueue()


def _queue_for(model: str | None) -> "GpuQueue | _NoQueue":
    """按模型前缀选队列。**判据是前缀，不是"有没有 key"** ——
    没配 key 时云端请求会回落本地，那时它确实该排队，但那次排队发生在
    回落之后、不在这个层面，这里仍然按用户的选择来分。"""
    if (model or "").startswith("deepseek/"):
        return _NO_QUEUE
    return _GPU


# --------------------------------------------------------------------------
# 排队 ETA：从审计的历史 elapsed_s 里估"一次推理要多久"
# --------------------------------------------------------------------------
# ★ 为什么不用固定值：46s 是 7b 在 780M 上的实测，换 3b、换云、换更长的文档就全不对了。
#   而审计里每条都记了 elapsed_s（见 mvp/llm.py），机器自己会说现在到底多慢。
#   实测那 64 条的中位数是 34.7s —— 比"记忆里的 46s"准得多，也比它稳。
#
# ⚠️ elapsed_s 量的是**模型调用本身**（mvp/llm.py:171），不含排队 —— 拿它估排队不会自相关。
_ETA_TTL = 300.0                      # 秒。审计文件越长读起来越贵，缓存 5 分钟足够
_ETA_WINDOW = 20                      # 取最近多少条做估计
_ETA_FALLBACK = 45.0                  # 一条历史都没有时的兜底（本机 7b 的实测值）
_ETA_CACHE: dict[str, float | None] = {"at": 0.0, "value": None}


def _per_request_seconds() -> float:
    """一次推理大概多少秒：**最近 20 条 elapsed_s 的中位数**。

    ⚠️ 这里**用的是中位数，不是 EMA** —— 方案原文写的是 EMA，实测下来它在这个数据上
       是错的。同一份真实审计（64 条）三种估法的结果：

           中位数（全量）      34.7s     ← 方案原文引用的那个数
           EMA α=0.1（全量）   69.2s
           EMA α=0.3（全量）   90.8s     ← 方案原文的口径，显示给用户就是"约 181 秒"
           中位数（最近 20 条） 47.1s     ← 现在用的这个

       EMA 之所以飞掉：序列尾部有两三个 100~150s 的长文档样本（最大 149.7s），
       而指数加权对尾部异常值没有任何抵抗力 —— 一个 150s 能把整条曲线拽上去半天。
       在一个"只是给用户一个心理预期"的数字上，**抗异常值比跟得上趋势重要**：
       说 47 秒而实际 35 秒，用户顶多觉得快；说 181 秒而实际 35 秒，
       用户会直接关掉页面或者去点第二次。

       取最近 20 条而不是全量：机器确实在变慢（全量中位 34.7s、最近 20 条中位 47.1s），
       老数据不该一直拖着现在的估计。中位数同时保证了这两件事。

    ⚠️ 量的是**模型调用本身**（mvp/llm.py:171），不含排队 —— 拿它估排队不会自相关。
    """
    cached = _ETA_CACHE["value"]
    if cached is not None and time.time() - float(_ETA_CACHE["at"] or 0.0) < _ETA_TTL:
        return cached

    # _audit_records() 是倒序的（最新在前），取最近 N 条直接用
    vals = [
        float(r["elapsed_s"])
        for r in _audit_records()[:_ETA_WINDOW]
        if isinstance(r.get("elapsed_s"), (int, float)) and r["elapsed_s"] > 0
    ]
    if not vals:
        # ★ **兜底值不进缓存**。缓存是给"算一次要用到整份审计"这件事准备的，
        #   而一个凭空来的 45s 一旦被缓存，第一轮真实数据要在 TTL（5 分钟）之后
        #   才进得来 —— 那恰好是用户第一次、也是唯一一次盯着这个数字看的时候。
        return _ETA_FALLBACK

    v = min(max(statistics.median(vals), 5.0), 300.0)

    _ETA_CACHE["at"] = time.time()
    _ETA_CACHE["value"] = v
    return v


# --------------------------------------------------------------------------
# 熔断：每天最多花掉多少次**云端**调用
# --------------------------------------------------------------------------
# ★ 计数放在内存里，启动时从审计补齐。为什么不每次去数审计：
#   审计是 append-only 且只增不减，每来一个请求读一遍全文件的代价会随时间涨上去。
#
# ⚠️ 已知的边界（写在这是为了别当成 bug）：内存计数在进程重启后靠审计重建，
#   而审计**只在 save_report=True 时才写**。也就是说"大量 save_report=false 的调用
#   + 重启"能绕过它。之所以接受：能重启这个服务的人本来就能改配置，
#   而这道闸防的是**局域网里的别人**，他们既不能重启也不该有 shell。
_QUOTA: dict[str, Any] = {"date": None, "used": 0}


def _is_cloud(model: str | None) -> bool:
    """只有云端模型才计费。判据是模型前缀 —— 与 `_queue_for()` 同一套判据，
    两处必须一致，否则会出现"排队按本地算、计费按云端算"这种对不上的口径。"""
    return bool(model) and model.startswith("deepseek/")


def _count_cloud_today() -> int:
    """审计里今天的云端调用条数。"""
    today = datetime.now().date()
    n = 0
    for r in _audit_records():
        if r.get("provider") != "deepseek":
            continue
        try:
            if datetime.fromisoformat(r.get("ts") or "").date() == today:
                n += 1
        except ValueError:
            continue
    return n


def _quota_state() -> dict:
    """今天的额度。跨天归零；进程刚起时从审计补齐。

    ★ 为什么必须从审计补齐：内存计数器一重启就归零，
      而"重启一下就能再白嫖满额"正是熔断要防的事（重启比等一天容易多了）。
    """
    today = datetime.now().date()
    if _QUOTA["date"] != today:
        _QUOTA["used"] = _count_cloud_today() if _QUOTA["date"] is None else 0
        _QUOTA["date"] = today
    limit = config.DAILY_CLOUD_CALL_LIMIT
    return {
        "limit": limit,
        "used": _QUOTA["used"],
        "remaining": None if limit <= 0 else max(0, limit - _QUOTA["used"]),
    }


def _quota_block() -> dict | None:
    """额度用完了就返回一个可读的拒绝体，否则 None。"""
    q = _quota_state()
    if q["remaining"] is None or q["remaining"] > 0:
        return None
    return {
        "error": "QUOTA_EXCEEDED",
        "message": (
            f"今天的云端额度已用完（{q['limit']} 次/天）。"
            "这是为了防止账单失控设的闸，不是故障。"
        ),
        "detail": {
            "limit": q["limit"],
            "used": q["used"],
            "hint": "改用本地模型不占额度（本机推理不花钱）；"
                    "或把 LEGAL_DAILY_CLOUD_CALLS 调大后重启分析服务。",
        },
    }


def _quota_charge() -> None:
    """记一次。★ **在发出去之前记，不是发成功之后记** ——
    熔断宁严勿宽：少算一次就是账单上的一个洞，多算一次只是让人早一天碰到闸。"""
    _quota_state()
    _QUOTA["used"] += 1


def _queued_payload(ahead: int) -> dict[str, Any]:
    """`queued` 事件 / 健康检查里的排队信息。

    `eta_s` 算的是 **(ahead + 1) × 单次耗时** —— 多算的那个是**正在跑的这一次**。
    不给这个数的话，前面只有一个人时 ETA 会显示成 0 秒，而实际上还要等整整一轮。
    口径上它是**上界**（正在跑的那个可能已经跑了一半），说"约"是诚实的。
    """
    per = _per_request_seconds()
    return {
        "ahead": ahead,                                   # 排在我前面的人数
        "waiting": _GPU.waiting,                          # 全系统正在等的人数（含自己）
        "per_request_s": round(per, 1),
        "eta_s": round((ahead + 1) * per),
    }


# --------------------------------------------------------------------------
# 契约 DTO
# --------------------------------------------------------------------------
class AnalyseRequest(BaseModel):
    query: str = Field(..., min_length=1, description="用户的法律问题")
    mode: Literal["auto", "civil", "criminal", "procedure"] = "auto"
    model: str | None = Field(None, description="覆盖默认模型，如 qwen2.5:3b-instruct")
    seed: int | None = Field(None, description="采样种子（注意：带 JSON Schema 时无效，见 config.SEED）")
    save_report: bool = True
    # ★ 报告归属人。**由网关解出口令后覆盖写入**（见 AnalyseController.withUser），
    #   客户端自填的值一律会被盖掉，直接打 :8000 才可能塞进来 —— 而那个端口只监听
    #   本机、没有鉴权，本来就不对外。
    #   为 None（CLI、脚本、直连 Python）时审计里**不写 user 字段** ——
    #   "没有归属"与"归属为空"是两件事，前者才是旧报告的形态。
    user: str | None = Field(None, description="报告归属人（网关写入，客户端自填无效）")
    # ★ 长文档模式：query 里装的是**整篇文书**而不是一句话。开启后检索改走
    #   `Retriever.search_document`（分块联合召回），正文按 DOC_MAX_CHARS 截断送模型，
    #   并把"截断了多少"写进报告。两条路的差别见 mvp/analyse.py 里那段注释。
    document: bool = Field(False, description="把 query 当作整篇文书处理（长文档模式）")


class ExtractRequest(BaseModel):
    """上传解析的请求体。

    ★ **为什么用 base64 装 JSON，而不是 multipart 文件上传**：
      multipart 要多引一个 `python-multipart`，还要在网关新开一条"按字节流传"
      的转发通道（现在的 AnalysisProxy 只会发 JSON 字符串）。而 base64 走的是
      已有的那条路 —— **网关一行都不用改**，Python 侧也不用添依赖。
      代价是载荷膨胀 33%，对一个判决书（几 MB）无所谓。
    """

    filename: str = Field(..., description="原文件名。**只用来取后缀选解析器**")
    content_b64: str = Field(..., description="文件内容的 base64")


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
                scored: list, report_file: str | None,
                queued_s: float | None = None) -> dict:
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
        # ★ 排队等了多久。**同步端点没有 SSE，这是它唯一的排队反馈渠道** ——
        #   所以刻意不返 202/503 去表达"在排队"：那会破坏"状态码原样透传"的语义
        #   （422 = 库未覆盖是设计如此，不能被排队这件事挤掉同一个通道）。
        #   流式端点走 queued 事件，那里不填这个字段。
        "queued_s": queued_s,
        "disclaimer": getattr(mode, "disclaimer", config.DISCLAIMER),
    }


# --------------------------------------------------------------------------
# 接口
# --------------------------------------------------------------------------
@app.get("/api/v1/health")
def health():
    """自身 + Ollama 的健康状态。上层网关可以聚合这个和它自己的。"""
    h = llm.health()
    cloud = llm.cloud_status()
    rets = _retrievers()
    return {
        # 只要有一条可用路径就算可用：本地 Ollama **或**已配置的云端。
        # 两者都不可用时才 ok:false —— 否则"本地模型没装 / 隧道没开"会被前端
        # 误判成"整个分析服务挂了"，把可用的云端档也一起挡掉。
        "ok": h["ok"] or bool(cloud["ok"]),
        "ollama": {"ok": h["ok"], "host": config.OLLAMA_HOST,
                   "models": h["models"], "error": h["error"]},
        # `laws` 是**从库里现算的覆盖范围**（每个模式的法规名去重），
        # ★ 不写死在前端：界面原来那段"民法典全量 + 劳动合同法 + 民间借贷规定"
        #   是硬编码的字符串，库里加一部法它就变成假话，而且**没有人会发现**。
        "norms": {k: {"count": len(r.norms),
                      "threshold": r.tuning.min_relevance,
                      "laws": sorted({n.law for n in r.norms if n.law})}
                  for k, r in rets.items()},
        "model": config.MODEL,
        "num_predict": config.NUM_PREDICT,
        # ★ 排队状态。系统状态页在"点了没反应"时要能回答"是我没点成功，还是前面有人" ——
        #   这一项就是那个答案。`eta_s` 是**下一位**的预计等待，不是当前排队的每个人的。
        "queue": {
            "running": _GPU.running,
            "waiting": _GPU.waiting,
            "per_request_s": round(_per_request_seconds(), 1),
            "eta_s": round((_GPU.waiting + (1 if _GPU.running else 0))
                           * _per_request_seconds()),
        },
        # 云侧状态。**只报配置，不探测网络** —— 没配 key 时联网也只会拿一个 401，
        # 而"没配 key"和"网络不通"对用户是两件事，混报会让人去查网络。
        "cloud": cloud,
        # 额度状态给系统状态页看："今天还能问几次"是用户该知道的事 ——
        # 撞上 429 才知道，体验上等于系统坏了。
        "quota": _quota_state(),
    }


@app.get("/api/v1/models")
def list_models():
    """可用模型清单 —— 前端模型下拉的数据源。

    ★ 为什么要有这个接口：下拉框原来是**硬编码两项**（在 `ConsultView.vue` 里），
      而"有哪些模型可用"是一台机器 + 一份配置的函数：本机装了哪个 7b、服务端有没有
      配云 key，前端都无从知道。硬编码的下拉必然漂移 ——
      要么列出一个没 pull 的模型，要么漏掉刚装的，而两种都表现为"选了没反应"。

    ⚠️ 与 `/api/v1/norms` 一样，这个接口**不含任何咨询内容**，但**不破例免鉴权**：
      前端每个请求都带口令，为它单开口子只会形成一个"按内容敏感性逐个谈"的先例。
    """
    return {
        "models": llm.catalog(),
        "default": config.MODEL,          # 无前缀 = 本机默认
        "allow_user_key": config.ALLOW_USER_KEY,
        # 本地那一档"约多少秒"由这里给：它是**实测 EMA**，不是写死的数字
        # （见 _per_request_seconds 的说明：中位数，不是方案原文写的 EMA）
        "local_per_request_s": round(_per_request_seconds(), 1),
        "cloud": llm.cloud_status(),
        "quota": _quota_state(),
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


# ──────────────────────────────────────────────────────────────────────────
# 上传解析：把 PDF/Word 变成正文，**不调模型**
# ──────────────────────────────────────────────────────────────────────────
# ★ 为什么单独一个端点，而不是"上传即分析"：解析和推理是两件事，代价也差两个数量级
#   （解析零点几秒、推理几十秒）。分成两步之后，用户能在**花掉一次模型调用之前**
#   看到"这份文件到底读出来多少字、有没有被截断"—— 扫描件读不出文字时，
#   这一点是唯一能提前发现问题的机会。
# ★ 也不用 SSE：这一步本来就是秒回，没有"进度"可言。
EXTRACT_MAX_BYTES = 16 * 1024 * 1024      # 单文件上限。判决书/合同几 MB，16MB 足够
# 正文上限。⚠️ 不是给模型看的（模型只吃 DOC_MAX_CHARS=4000），而是**给审计和报告兜底**：
# 审计里 query 记的是全文，不限的话一条 20 万字的记录会把 audit.jsonl 撑爆。
EXTRACT_MAX_CHARS = 20000


@app.post("/api/v1/extract")
def extract_document(req: ExtractRequest):
    """解析上传的文档，返回**清洗后**的正文。失败一律给可操作的提示。"""
    from mvp import docparse

    suffix = Path(req.filename or "").suffix.lower()
    # 先按后缀把话说清楚再动手 —— docparse 对不支持的格式本来就是这么设计的
    if suffix in docparse.KNOWN_UNSUPPORTED:
        return JSONResponse(status_code=400, content={
            "error": "UNSUPPORTED_FORMAT",
            "message": docparse.KNOWN_UNSUPPORTED[suffix]})
    if suffix not in docparse.SUPPORTED:
        return JSONResponse(status_code=400, content={
            "error": "UNSUPPORTED_FORMAT",
            "message": f"支持的文件类型：{'、'.join(sorted(docparse.SUPPORTED))}。"
                       f"你给的是「{suffix or '无后缀'}」。"})

    try:
        raw = base64.b64decode(req.content_b64, validate=True)
    except (binascii.Error, ValueError):
        return JSONResponse(status_code=400, content={
            "error": "BAD_UPLOAD",
            "message": "文件内容不是合法的 base64，可能是传输中被截断了。重试一次。"})
    if not raw:
        return JSONResponse(status_code=400, content={
            "error": "BAD_UPLOAD", "message": "文件是空的。"})
    if len(raw) > EXTRACT_MAX_BYTES:
        return JSONResponse(status_code=413, content={
            "error": "TOO_LARGE",
            "message": f"文件 {len(raw) / 1048576:.1f} MB，超过上限 "
                       f"{EXTRACT_MAX_BYTES // 1048576} MB。"
                       "判决书/合同通常远小于这个数 —— 若确实是扫描件，"
                       "可以只截取相关章节再上传。"})

    # docparse 收的是路径（它要按后缀选解析器、PDF 还要分页），所以落一个临时文件。
    # ⚠️ 后缀**必须取自上面校验过的那个**，不能让调用方用别的字段左右路径。
    fd, tmp_name = tempfile.mkstemp(suffix=suffix, prefix="legal-upload-")
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(raw)
        try:
            d = docparse.extract(tmp_name)
        except docparse.DocError as e:
            # DocError 的消息本来就是写给用户看的（"这个 .docx 里没有 word/document.xml…"）
            # ⚠️ 用 **400 而不是 422**：本项目的 422 被占用了，它专门表示
            #   "法条库未覆盖"（红线 2），而 client.ts 的 post() 见到 422 就按
            #   NotCoveredPayload 解析。这里若也返 422，"这个 PDF 读不出来"
            #   会在界面上显示成"法条库没覆盖这个问题"——两个完全不同的意思。
            return JSONResponse(status_code=400, content={
                "error": "PARSE_FAILED", "message": str(e)})
    finally:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass

    text = d.text
    truncated = len(text) > EXTRACT_MAX_CHARS
    if truncated:
        text = text[:EXTRACT_MAX_CHARS]

    # ⚠️ 用**用户上传时的原名**，不是 `d.source` —— 后者是 docparse 从路径里取的，
    #   而那个路径是我们自己的临时文件（`legal-upload-xxxx`）。把内部临时名回给
    #   用户既没有信息量，也把实现细节漏了出去。
    #   `.name` 再取一次 basename：文件名来自客户端，可能带路径（`../../x.docx`）。
    shown_name = Path(req.filename or "").name or f"上传的{d.fmt}"
    return {
        "text": text,
        "source": shown_name,
        "fmt": d.fmt,
        "pages": d.pages,
        "chars": len(d.text),          # 清洗后的**真实**字数（截断前）
        "truncated": truncated,
        "limit": EXTRACT_MAX_CHARS,
        "stats": d.stats(),
        "warnings": d.warnings,
    }


@app.post("/api/v1/analyse")
async def analyse_sync(req: AnalyseRequest):
    """同步版，给脚本 / curl 用。前端请用 SSE 版。

    ★ 排队反馈只能靠结果里的 `queued_s`（没有 SSE 可推），见 `_result_dto`。
    """
    ticket = _queue_for(req.model).enqueue()
    t0 = time.perf_counter()
    try:
        await ticket.wait()
        queued_s = round(time.perf_counter() - t0, 1)

        mode, decision = _pick_mode(req.query, req.mode)
        r = _retrievers()[mode.key]
        scored = r.search_scored(req.query)
        thr = r.tuning.min_relevance
        top = scored[0][1] if scored else 0.0

        if top < thr:
            # ★ 用 JSONResponse 直接返回顶层 payload，不要用 HTTPException ——
            #   它会把内容包成 {"detail": {...}}，上层就得解一层嵌套，契约不对称。
            #   ⚠️ 这条路径连模型都没调，却仍然排了队：门槛判定与检索都在闸门里面。
            #      没把检索挪到闸门外面是有意的（见 GpuQueue 的说明），
            #      但"被拒的问题也要排队"这件事本身记在这里，别以后当成 bug 查。
            return JSONResponse(status_code=422,
                                content=_not_covered(mode, r, top, thr))

        # ★ 熔断必须在**过了检索门槛之后**查：门槛没过的问题压根不调模型、
        #   一分钱不花，拿它去消耗额度等于把额度白白烧在拒答上。
        if _is_cloud(req.model):
            blocked = _quota_block()
            if blocked:
                return JSONResponse(status_code=429, content=blocked)
            _quota_charge()
        try:
            res = await asyncio.to_thread(
                A.analyse, req.query, r, model=req.model, mode=mode, seed=req.seed,
                user=req.user, document=req.document)
        except llm.LLMError as e:
            return JSONResponse(status_code=503,
                                content={"error": "LLM_ERROR", "message": str(e)})

        path = None
        if req.save_report:
            path = await asyncio.to_thread(A.save, res, req.query, mode=mode,
                                           user=req.user)
        return _result_dto(res, req.query, mode, decision, scored,
                           Path(path).name if path else None, queued_s=queued_s)
    finally:
        ticket.done()


@app.post("/api/v1/analyse/stream")
async def analyse_stream(req: AnalyseRequest):
    """★ 前端主接口：SSE 推**阶段**，不推 token。

    为什么推阶段不推 token：模型输出的是 JSON，逐字符推给用户看
    是一堆 '{"facts":[{"id":"A' 这样的垃圾。阶段进度才有信息量。
    """
    async def gen():
        def sse(event: str, data: dict) -> str:
            return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"

        # ★ 排队登记必须在 `await` 之前做（enqueue 是同步的），而 `queued` 事件必须
        #   在 `ticket.wait()` **之前**发出去 —— wait() 一旦阻塞，这个生成器就停在那
        #   一行，前端在整段排队期间收不到**任何**事件。那不是"没显示排队"，是
        #   "没东西可显示"，用户看到的是"点了没反应"。
        ticket = _queue_for(req.model).enqueue()
        try:
            # 只在前 面真的有人时才发。没有等待却闪一格"排队中"，
            # 反而让人以为系统在忙 —— 排队提示的信噪比全靠这一点。
            if ticket.ahead:
                yield sse("queued", _queued_payload(ticket.ahead))
            await ticket.wait()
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
                # 熔断：位置与同步端点一致 —— 过了门槛才查，拒答不烧额度。
                if _is_cloud(req.model):
                    blocked = _quota_block()
                    if blocked:
                        # 走 error 事件而不是新造一种事件：前端已经有
                        # errorCode 的展示位（"分析服务没启动"和"额度用完"
                        # 属于同一类"这次没跑成"，处置不同但呈现方式一样）。
                        yield sse("error", blocked)
                        return
                    _quota_charge()
                yield sse("generating", {
                    "model": req.model or config.MODEL,
                    "num_predict": config.NUM_PREDICT,
                })
                try:
                    res = await asyncio.to_thread(
                        A.analyse, req.query, r, model=req.model, mode=mode,
                        seed=req.seed, user=req.user, document=req.document)
                except llm.TruncatedError as e:
                    # 截断是"这一轮没收住"，不是"模型不会" —— 分开报
                    yield sse("error", {"error": "TRUNCATED_OUTPUT", "message": str(e)})
                    return

                # ---- 4) 落盘 ----
                yield sse("verifying", {})
                path = None
                if req.save_report:
                    path = await asyncio.to_thread(A.save, res, req.query, mode=mode,
                                                   user=req.user)

                # ---- 5) 完成 ----
                yield sse("done", _result_dto(res, req.query, mode, decision,
                                              scored, Path(path).name if path else None))

            except llm.LLMError as e:
                yield sse("error", {"error": "LLM_ERROR", "message": str(e)})
            except Exception as e:                      # noqa: BLE001
                yield sse("error", {"error": "INTERNAL", "message": str(e)})
        finally:
            # ★ 幂等，而且**排队被取消时也必须走到**：客户端在排队期间关掉页面，
            #   生成器会被 close()，走到这里把登记撤掉 —— 否则队列里永远留着一个
            #   不存在的人，后面每个人看到的"前面还有 N 人"都会虚高一个。
            ticket.done()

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
