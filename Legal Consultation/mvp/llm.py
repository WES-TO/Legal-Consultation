"""Ollama 客户端。只用标准库 + httpx，不引入 torch。

关键点：Ollama 的 `format` 字段直接接 JSON Schema（structured outputs），
所以模型被约束成只能吐合法 JSON，省掉一整层解析容错。
"""
from __future__ import annotations

import json
import time

import httpx

from . import config


class LLMError(RuntimeError):
    pass


class TruncatedError(LLMError):
    """模型写到 num_predict 上限被切断，JSON 因此不完整。

    单独一个类型，是因为它和"模型不会写 JSON"的处置完全不同：
    前者**重试一次通常就好了**，后者只能换模型。

    实测（2026-09-23，3b，继承问题，num_predict=4000 连跑 4 次）：
        run1 eval=1020 stop     run2 eval=4000 length
        run3 eval=1182 stop     run4 eval=4000 length
    —— 输出长度是**双峰**的：要么自然收在 ~1000-1200，要么一路失控写满上限。
    所以**调高上限没用**（设多高它写多高），重试才是对症的：
    同一问题约一半的轮次能正常收尾。
    """


def _client(timeout: float) -> httpx.Client:
    """构造指向本机 Ollama 的 HTTP 客户端。

    ⚠️ 必须 trust_env=False。本机开着系统代理（mitmproxy 127.0.0.1:10090），
    而 httpx 只读 Windows 的 ProxyServer、**不读 ProxyOverride 绕过列表**，
    于是连 127.0.0.1:11434 也会被塞进代理，直接吃一个 502 Bad Gateway。
    Ollama 永远在本机，不需要、也不该走任何代理。
    """
    return httpx.Client(timeout=timeout, trust_env=False)


def _load_schema(path=None) -> dict:
    return json.loads((path or config.SCHEMA_FILE).read_text(encoding="utf-8"))


def _load_prompt(path=None) -> str:
    return (path or config.PROMPT_FILE).read_text(encoding="utf-8")


def health() -> dict:
    """返回 {"ok": bool, "models": [...], "version": str, "error": str}"""
    try:
        with _client(8) as c:
            r = c.get(f"{config.OLLAMA_HOST}/api/tags")
            r.raise_for_status()
            models = [m.get("name", "") for m in r.json().get("models", [])]
        return {"ok": True, "models": models, "version": "", "error": ""}
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "models": [], "version": "", "error": str(e)}


def list_models() -> list[str]:
    h = health()
    if not h["ok"]:
        raise LLMError(h["error"])
    return h["models"]


def has_model(model: str | None = None) -> bool:
    """宽松匹配：qwen2.5:3b-instruct 与 qwen2.5:3b 视为同一个模型。"""
    model = model or config.MODEL
    base = model.split(":")[0]
    tag = model.split(":")[1] if ":" in model else None
    for m in list_models():
        if m == model:
            return True
        if m.split(":")[0] == base and (tag is None or m.endswith(tag)):
            return True
    return False


def chat_json(
    query: str,
    norms_block: str,
    *,
    model: str | None = None,
    timeout: float | None = None,
    prompt_file=None,
    schema_file=None,
    seed: int | None = None,
) -> tuple[dict, dict]:
    """单次调用，返回 (解析后的 dict, 运行元信息)。

    prompt_file / schema_file 为空时回落到 config 里的民事默认值，
    因此既有的民事调用点行为不变。

    seed 为 None 时回落到 config.SEED；两者都为 None 就不发送 seed 字段。

    ⚠️ 本调用带 `format`（结构化输出），实测 seed 与 temperature=0 都**不能**
    让输出复现（详见 config.SEED 处的说明）。seed 仅作记录，别依赖它。
    """
    prompt = (
        _load_prompt(prompt_file)
        .replace("{{NORMS}}", norms_block)
        .replace("{{QUERY}}", query)
    )
    options = {
        "temperature": config.TEMPERATURE,
        "num_ctx": config.NUM_CTX,
        "num_predict": config.NUM_PREDICT,
    }
    eff_seed = config.SEED if seed is None else seed
    if eff_seed is not None:
        options["seed"] = eff_seed

    payload = {
        "model": model or config.MODEL,
        "messages": [{"role": "user", "content": prompt}],
        "stream": False,
        # Ollama structured output：把 JSON Schema 直接交给 format
        "format": _load_schema(schema_file),
        "options": options,
        "keep_alive": config.KEEP_ALIVE,
    }

    t0 = time.perf_counter()
    try:
        with _client(timeout or config.LLM_TIMEOUT) as c:
            r = c.post(f"{config.OLLAMA_HOST}/api/chat", json=payload)
    except httpx.ConnectError as e:
        raise LLMError(
            "连不上 Ollama。请确认 Ollama 正在运行（任务栏托盘图标），"
            f"地址：{config.OLLAMA_HOST}"
        ) from e
    except httpx.ReadTimeout as e:
        raise LLMError(
            f"Ollama 推理超时（>{timeout or config.LLM_TIMEOUT:.0f}s）。"
            "可换更小模型，或调低 LEGAL_NUM_PREDICT。"
        ) from e

    if r.status_code >= 400:
        raise LLMError(f"Ollama 返回 {r.status_code}: {r.text[:400]}")

    data = r.json()
    content = (data.get("message") or {}).get("content", "")
    elapsed = time.perf_counter() - t0

    done_reason = data.get("done_reason", "")
    try:
        parsed = json.loads(content)
    except json.JSONDecodeError as e:
        # 截断和"模型不会写 JSON"是两回事，报错必须分开 ——
        # 前者只要把上限放宽就好，后者才需要换模型。原来一律报
        # 「模型未返回合法 JSON」，把可修复的问题说成了不可修复的。
        if done_reason == "length":
            raise TruncatedError(
                f"模型输出被截断（写到 {config.NUM_PREDICT} token 上限就停了），"
                "JSON 因此不完整。\n"
                "   这不是模型不会写，是这一轮没收住 —— 同一问题换个采样通常会正常收尾。\n"
                "     换更强的模型会稳得多：--model qwen2.5:7b-instruct\n"
                f"   截断处：…{content[-160:]}"
            ) from e
        raise LLMError(f"模型未返回合法 JSON：{content[:300]}") from e

    eval_count = data.get("eval_count") or 0
    meta = {
        "elapsed_s": round(elapsed, 1),
        "eval_count": eval_count,
        "prompt_eval_count": data.get("prompt_eval_count") or 0,
        "tok_per_s": round(eval_count / elapsed, 1) if elapsed > 0 and eval_count else None,
        "model": data.get("model", model or config.MODEL),
        "done_reason": data.get("done_reason", ""),
        # 记下实际用的 seed，否则审计日志里的结果无法复现
        "seed": eff_seed,
    }
    return parsed, meta
