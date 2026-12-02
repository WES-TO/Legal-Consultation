"""模型调用的**唯一**出口：本机 Ollama + 云端 DeepSeek，按模型 id 前缀派发。

只用标准库 + httpx，**不引入任何模型 SDK**（openai / anthropic 都不装）——
两个协议都是普通 HTTP JSON，引 SDK 只会多一份要跟着升级的依赖。

保留在同一个文件里的理由：README 与其他几份文档都写着「全项目只有一处模型调用点
（`mvp/llm.py`）」，那是这个项目最值钱的一条结构性质（换模型只改这里）。
拆成包会把这条性质变成"看起来在 llm 里，其实在 llm/providers/*"。

模型 id 写法：`<provider>/<model>`，**无前缀一律当 ollama** ——
既有的 CLI、审计记录、bench 报告、历史报告里存的全是无前缀的 `qwen2.5:7b-instruct`，
无前缀 = 本地 这条规则让它们一个都不用改。

云侧规格与取舍见《模型路线与部署方案》§9；官方文档核对日期 2026-10-08。
"""
from __future__ import annotations

import hashlib
import json
import random
import threading
import time
from typing import Any

import httpx

from . import config


# ---------------------------------------------------------------------------
# 错误类型
# ---------------------------------------------------------------------------
class LLMError(RuntimeError):
    pass


class TruncatedError(LLMError):
    """模型写到输出上限被切断，JSON 因此不完整。

    单独一个类型，是因为它和"模型不会写 JSON"的处置完全不同：
    前者**重试一次通常就好了**，后者只能换模型。

    实测（2026-09-23，3b，继承问题，num_predict=4000 连跑 4 次）：
        run1 eval=1020 stop     run2 eval=4000 length
        run3 eval=1182 stop     run4 eval=4000 length
    —— 输出长度是**双峰**的：要么自然收在 ~1000-1200，要么一路失控写满上限。
    所以**调高上限没用**（设多高它写多高），重试才是对症的：
    同一问题约一半的轮次能正常收尾。

    ⚠️ 云端同样会出现（`finish_reason == "length"`），映射到同一个类型，
    上层那一处重试逻辑因此对本地和云端**都生效**，不必写两遍。
    """


class CloudUnavailable(LLMError):
    """云端这次用不了：余额不足 / 超并发 / 服务端错误 / 超时 / 空响应。

    ★ 单独一个类型，是因为它的处置是**自动回落到本地**，而这是唯一一种
    "可以换个地方把事办了"的失败。别的失败（请求体非法、模型不会写 JSON）
    换到本地一样办不成 —— 回落只是把同一个错误再犯一次，还会浪费一次本地推理。

    ⚠️ **不含 TruncatedError**：截断是采样没收住，本地 7b 更慢也更不会写，
    回落过去只是把 46 秒再烧一遍。截断该由 analyse.py 原地重试。
    """


class CloudBadOutput(CloudUnavailable):
    """云端**这次没给出可用的结构化输出**：空内容、JSON 不合法、或缺必需字段。

    ★ 归到"可回落"那一类（而不是像截断那样原地抛），但**原因和"服务端故障"要分开**：
      服务端故障重试是在**等它恢复**；这里重试是在**换一次采样** ——
      模型这一轮没写全，下一轮通常就好了（本地 7b 的截断就是这个规律：
      同一问题约一半轮次能正常收尾）。
    ★ 规格要求这么做（《方案》§9.10 / §10 清单）：
      "Schema 不符 → **重试一次** → 仍不符则降级"、"空内容 / **解析失败**重试"。
      一开始的实现是直接抛 LLMError —— 既没重试也没降级，**和规格不一致**。
      实测代价：思考档问一句「房东不退我押金怎么办」直接报
      `模型返回的 JSON 缺必需字段：['confidence']`，用户看到的是一个错误而不是答案。
    """


class CloudTimeout(CloudUnavailable):
    """云端**整条请求超了总时限**。

    ★ 单独一个类型，因为它的重试策略和别人相反：**不重试，直接回落**。
      429/5xx 是"这一下不顺，退避一下再来"；而一条挂满 3 分钟没吐一个字的连接，
      再等它 3 分钟几乎不会变成好事，倒是有可能一路挂到服务端 10 分钟的上限。
      实测踩过：基准测试里有一条**整整挂了 20 分钟**。
    """


# ---------------------------------------------------------------------------
# 模型 id
# ---------------------------------------------------------------------------
def resolve_model(model_id: str) -> tuple[str, str, bool]:
    """`<provider>/<model>` → (provider, 上游模型名, 是否思考模式)。

    · 无前缀 = ollama（**不是**"未知"）—— 旧值全部落在这里；
    · `deepseek/<目录里的 id>` → 目录项决定真实模型名与思考开关；
    · `deepseek/<任意名>` → 直通，当作非思考档（临时试新模型时用）。

    思考开关**必须由这里决定**：它是模型的属性，不是调用方每次自己拼的参数。
    拼散在各调用点，早晚会出现"某条路径忘了关掉思考模式"——
    而症状是又慢又贵，且不会有任何报错。
    """
    if "/" in model_id:
        provider, name = model_id.split("/", 1)
    else:
        provider, name = "ollama", model_id

    if provider == "ollama":
        return "ollama", name, False
    if provider == "deepseek":
        for e in config.CLOUD_MODELS:
            if e["id"] == model_id:
                return "deepseek", e["model"], bool(e["thinking"])
        return "deepseek", name, False
    raise LLMError(
        f"未知的模型前缀：{model_id!r}。只认 `ollama/<模型>` 与 `deepseek/<模型>`，"
        "或者不带前缀（＝本机 Ollama）。"
    )


def _user_id(user: str | None) -> str | None:
    """把"是谁"换成匿名 id 传给云端。

    ★ 官方明确要求 `user_id` **不得包含任何隐私信息**，而网关解出来的是人名
    （"张三"）。直接传等于把当事人/同事的姓名发给第三方，还写进对方的内容安全
    归因里。所以这里只传一个不可逆的短哈希 —— 它对云端的作用（KVCache 隔离、
    内容安全归因、调度隔离）一个不少，而"是谁"这个信息出不了本机。
    """
    if not user:
        return None
    return "u_" + hashlib.sha256(user.encode("utf-8")).hexdigest()[:16]


# ---------------------------------------------------------------------------
# 模型目录（前端下拉 + /api/v1/models 的数据源）
# ---------------------------------------------------------------------------
def _bench_metrics(model_id: str) -> dict | None:
    """从 `out/bench` 的评测汇总里算这个模型的**实测表现**。没有评测就返回 None。

    ★ 为什么不把"答得怎么样"写死在标签里：这个项目已经栽过一次 ——
      `ConsultView` 把刑事门槛写死成 14，后来门槛重标成 26.5，那条线就一直画在错的
      位置上，而且**不会有人发现**（一个写死的数字不会跟着标定变）。
      模型的实测表现比门槛变得还勤（换机器、改提示词、重标检索都会变），
      写死等于给未来的自己埋一个看不见的谎。所以这里每次去读现成的评测结果：
      跑完 `tools/benchmark.py`，界面上的介绍自己就更新了。

    文件名约定与 `tools/benchmark.py` 的 tag 一致：`:` `.` `/` 全换成 `-`
    （它那边只换前两个，云端模型 id 带 `/` 会让报告写进不存在的子目录 ——
    这个 bug 已经修了，两处的规则现在必须保持一致）。
    """
    tag = model_id.replace(":", "-").replace(".", "").replace("/", "-")
    f = config.BENCH / f"{tag}-summary.json"
    try:
        data = json.loads(f.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    if not isinstance(data, list) or not data:
        return None

    ran = [s for s in data if not s.get("error")]
    if not ran:
        return None
    cites = [len(s.get("cited_ids") or []) for s in ran]
    elapsed = [s["elapsed_s"] for s in ran if isinstance(s.get("elapsed_s"), (int, float))]
    return {
        "n": len(data),
        "ran": len(ran),
        # 被检索门槛拒掉的条数 —— 那是**检索层**的事，不是模型答错了，
        # 所以单独一个数，不和"闸门没通过"混在一起。
        "refused": len(data) - len(ran),
        "gate_passed": sum(1 for s in ran if s.get("passed")),
        "no_cite": sum(1 for c in cites if c == 0),
        "elapsed_med": round(sorted(elapsed)[len(elapsed) // 2], 1) if elapsed else None,
        "scope": "内置 30 条（民事 15 + 刑事 15）",
    }


def catalog() -> list[dict]:
    """可用模型清单。云端来自配置（静态），本地来自 Ollama 的**实况**。

    ⚠️ 本地那几个**不能写死**：写死就会出现"下拉里有、其实没 pull"这种
    最容易被当成 bug 的不一致（而且换台机器就更假）。
    """
    out: list[dict] = []
    key_ok = bool(config.DEEPSEEK_API_KEY)
    for e in config.CLOUD_MODELS:
        out.append({
            "id": e["id"], "model": e["model"], "label": e["label"],
            "tier": e["tier"], "tier_order": e["tier_order"],
            "note": e["note"], "provider": "deepseek", "thinking": bool(e["thinking"]),
            "available": key_ok,
            "unavailable_reason": "" if key_ok else "服务端未配置 DEEPSEEK_API_KEY",
            # 实测表现（来自 out/bench 的评测汇总，没有就是 None）
            "measured": _bench_metrics(e["id"]),
        })

    h = health()
    ollama_ok = bool(h.get("ok"))
    installed = set(h["models"]) if ollama_ok else set()
    # ⚠️ **向量模型不能出现在这里**。`/api/tags` 把 bge-m3 也列出来了，
    #   但它是拿来算 embedding 的，不能对话 —— 用户选中它必然失败，
    #   而且是那种"点了没反应"的失败（看不到原因）。
    skip = {config.EMBED_MODEL, config.EMBED_MODEL.split(":")[0]}

    # ★ 禁用的模型（去安全对齐的 abliterated 等）一并排除。
    #   它们装在 Ollama 里就会被 /api/tags 认出来，但**不该出现在下拉里** ——
    #   法律场景下模型必须有稳定的拒绝能力，去掉对齐的版本跑出什么都不奇怪。
    banned = [p for p in getattr(config, "BANNED_MODEL_PATTERNS", []) if p]

    def _is_banned(name: str) -> bool:
        low = name.lower()
        return any(p in low for p in banned)

    # ★ 两个来源并起来去重，缺一不可：
    #   · config.LOCAL_MODELS —— 声明式的档位清单（保证 Ollama 没跑时
    #     **下拉里仍然看得见本地档**）；
    #   · Ollama /api/tags —— 实况（保证装了清单外的模型也认得出来）。
    local: list[str] = []
    for m in list(config.LOCAL_MODELS) + sorted(installed):
        if m.split(":")[0] in skip or m in local or _is_banned(m):
            continue
        local.append(m)

    # ★ 哪个本地档算"正规的本地档"（tier 显示「本地」、排最前）。
    #   **不能拿 `config.MODEL` 直接比**：云上部署会把 LEGAL_MODEL 改成一个
    #   云端档，那时它一个本地模型都匹配不上，三个本地档会全被降级成
    #   「仅验链路」—— 7b 明明是正规档，却被写上"别用于正式分析"。
    #   所以：默认模型本身就是本地档就用它；否则取清单第一个
    #   （本项目认定的本地默认档，默认 qwen2.5:7b-instruct）。
    default_is_local = resolve_model(config.MODEL)[0] == "ollama"
    local_default = (config.MODEL if default_is_local
                     else (config.LOCAL_MODELS[0] if config.LOCAL_MODELS else ""))
    # ★ 本地档排在哪儿，取决于这台机器**此刻有没有 Ollama**：
    #   · 有 → 排最前（10）。"案情能不能出本机"是用户要回答的第一个问题，
    #     本地档排最后会逼他先读完四个云端档才看到它。
    #   · 没有 → 排最后（95/96）。此时选它会连不上，放第一位是让人踩坑；
    #     但它仍要**看得见**，否则用户以为这套系统压根不支持本地档。
    main_rank, other_rank = (10, 90) if ollama_ok else (95, 96)

    for m in local:
        is_main = m == local_default
        note = ("案情只在这台电脑上处理、不发给外部公司（但要排队）"
                if is_main else
                "只用来验链路：答得反的概率明显更高，别用于正式分析")
        if not ollama_ok:
            note += "。⚠ 当前没检测到本机 Ollama，选它会连不上"
        out.append({
            "id": f"ollama/{m}", "model": m,
            "measured": _bench_metrics(f"ollama/{m}") or _bench_metrics(m),
            # 标签只写**不会变**的代价（免费 / 要排队）；秒数交给 measured，
            # 前端把它拼进第二行。写死一个数会随换模型/换机器立刻变假。
            "tier": "本地" if is_main else "仅验链路",
            "tier_order": main_rank if is_main else other_rank,
            "label": f"本地 {m}",
            # ★ 第二行 = "什么时候选它"。默认档和更小的档建议完全不同：
            #   小模型实测会一句法条都不引，只能验链路 —— 这条必须写明，
            #   否则用户看到"更快"就去用了，然后拿到一份被闸门撤回的结论。
            "note": note,
            "provider": "ollama", "thinking": False,
            # ★ **恒为可选**（向量模型已在上面 skip 掉）。为什么不做成
            #   "本机没装就禁用"：装没装是**这台机器此刻的状态**，
            #   Ollama 随时可能被起起来（也可能在另一台机器上）；
            #   禁用会让人以为"这套系统不支持本地档"。选错了会拿到一条
            #   写清原因的报错（note 里已提示），比一个永远灰着的选项好懂。
            "available": True, "unavailable_reason": "",
        })
    # ★ 按下拉里"一级级往上"的顺序排。用户是按需挑档次，不是按型号名挑，
    #   所以次序必须是档次序，不是"本地在前/云端在前"或者字母序。
    out.sort(key=lambda x: (x.get("tier_order", 999), x["id"]))
    return out


# ---------------------------------------------------------------------------
# 公共小工具
# ---------------------------------------------------------------------------
def _client(timeout: float, *, trust_env: bool) -> httpx.Client:
    """构造 HTTP 客户端。

    ⚠️ `trust_env` 两种情况必须分开，写一个是错的：

    · **本地 Ollama 要 False**。本机开着系统代理（mitmproxy 127.0.0.1:10090），
      而 httpx 只读 Windows 的 ProxyServer、**不读 ProxyOverride 绕过列表**，
      于是连 127.0.0.1:11434 也会被塞进代理，直接吃一个 502。
      Ollama 永远在本机，不需要、也不该走任何代理。

    · **云端要 True**。api.deepseek.com 是外部地址，如果这台机器本来就要靠代理
      才能出去（本机确实装了 mitmproxy），绕过代理等于连不上。
      走代理会不会有别的代价（谁会看到这个 key）是**部署问题**，
      不该由这里的默认值替人决定 —— 要绕开就设 `NO_PROXY=api.deepseek.com`。
    """
    return httpx.Client(timeout=timeout, trust_env=trust_env)


def _load_schema(path=None) -> dict:
    return json.loads((path or config.SCHEMA_FILE).read_text(encoding="utf-8"))


def _load_prompt(path=None) -> str:
    return (path or config.PROMPT_FILE).read_text(encoding="utf-8")


def _build_prompt(prompt_file, query: str, norms_block: str) -> str:
    return (
        _load_prompt(prompt_file)
        .replace("{{NORMS}}", norms_block)
        .replace("{{QUERY}}", query)
    )


# ---------------------------------------------------------------------------
# 本地：Ollama
# ---------------------------------------------------------------------------
def health() -> dict:
    """Ollama 的健康。返回 {"ok": bool, "models": [...], "version": str, "error": str}"""
    try:
        with _client(8, trust_env=False) as c:
            r = c.get(f"{config.OLLAMA_HOST}/api/tags")
            r.raise_for_status()
            models = [m.get("name", "") for m in r.json().get("models", [])]
        return {"ok": True, "models": models, "version": "", "error": ""}
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "models": [], "version": "", "error": str(e)}


def cloud_status() -> dict:
    """云端的**配置**状态。不探测网络 —— 没配 key 时联网也只会拿一个 401，
    而 401 与"网络不通"对用户是两件事，混在一起报会让人去查网络。"""
    ok = bool(config.DEEPSEEK_API_KEY)
    return {
        "ok": ok,
        "configured": ok,
        "base": config.DEEPSEEK_BASE_URL,
        "models": [e["id"] for e in config.CLOUD_MODELS],
        "error": "" if ok else "未配置 DEEPSEEK_API_KEY（云端模型不可用，本地不受影响）",
    }


def list_models() -> list[str]:
    h = health()
    if not h["ok"]:
        raise LLMError(h["error"])
    return h["models"]


def has_model(model: str | None = None) -> bool:
    """宽松匹配：qwen2.5:3b-instruct 与 qwen2.5:3b 视为同一个模型。

    只看本地。云端模型不在 Ollama 里，硬套这个函数会把
    `deepseek/deepseek-flash` 判成"没装"。
    """
    model = model or config.MODEL
    if "/" in model:
        return False
    base = model.split(":")[0]
    tag = model.split(":")[1] if ":" in model else None
    for m in list_models():
        if m == model:
            return True
        if m.split(":")[0] == base and (tag is None or m.endswith(tag)):
            return True
    return False


def _ollama_chat(prompt: str, schema: dict, *, model: str | None, timeout: float | None,
                 seed: int | None, num_predict: int | None = None) -> tuple[dict, dict]:
    """本机 Ollama 调用。**这一支是从旧 chat_json 平移过来的，行为零变化。**

    Ollama 的 `format` 直接接 JSON Schema（结构化输出），所以模型被约束成
    只能吐合法 JSON，省掉一整层解析容错 —— 云端没有这个待遇，见 `_deepseek_chat`。
    """
    options = {
        "temperature": config.TEMPERATURE,
        "num_ctx": config.NUM_CTX,
        "num_predict": num_predict if num_predict is not None else config.NUM_PREDICT,
    }
    eff_seed = config.SEED if seed is None else seed
    if eff_seed is not None:
        options["seed"] = eff_seed

    payload = {
        "model": model or config.MODEL,
        "messages": [{"role": "user", "content": prompt}],
        "stream": False,
        "format": schema,
        "options": options,
        "keep_alive": config.KEEP_ALIVE,
    }

    t0 = time.perf_counter()
    try:
        with _client(timeout or config.LLM_TIMEOUT, trust_env=False) as c:
            r = c.post(f"{config.OLLAMA_HOST}/api/chat", json=payload)
    except httpx.ConnectError as e:
        # ★ 文案面向**使用者**，不是运维：原来那句"请确认 Ollama 正在运行
        #   （任务栏托盘图标），地址：http://127.0.0.1:11434"把托盘图标、
        #   本机地址这些实现细节摊给了用户 —— 云上部署时它更是彻底误导
        #   （那台机器上既没有 Ollama，也没有任务栏）。
        #   要排查，看 /api/v1/health 返回的 ollama.host / ollama.error。
        raise LLMError("连不上 Ollama。请稍后重试！") from e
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
        # 前者只要重试，后者才需要换模型。原来一律报
        # 「模型未返回合法 JSON」，把可修复的问题说成了不可修复的。
        if done_reason == "length":
            raise TruncatedError(
                f"模型输出被截断（写到 {options['num_predict']} token 上限就停了），"
                "JSON 因此不完整。\n"
                "   这不是模型不会写，是这一轮没收住 —— 同一问题换个采样通常会正常收尾。\n"
                "     换更强的模型会稳得多：--model qwen2.5:7b-instruct\n"
                f"   截断处：…{content[-160:]}"
            ) from e
        raise LLMError(f"模型未返回合法 JSON：{content[:300]}") from e

    eval_count = data.get("eval_count") or 0
    meta = {
        "provider": "ollama",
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


# ---------------------------------------------------------------------------
# 云端：DeepSeek（OpenAI 兼容协议）
# ---------------------------------------------------------------------------
# 官方文档要点（核对日期 2026-10-08，三条都直接影响本项目）：
#
#   ① **思考模式默认是开的**，默认 effort=high。本项目做的是"填结构化字段"，
#      思考模式明显增加延迟与输出 token（推理 token 同样计费），而且
#      **思考模式下 temperature / presence_penalty / frequency_penalty 全部无效**
#      （传了不报错，也不生效）——直接冲掉本项目的 TEMPERATURE=0.1。
#      ⇒ 非思考档必须显式发 {"thinking": {"type": "disabled"}}。
#
#   ② **只有 json_object，没有 json_schema 严格模式**。它只保证"是合法 JSON"，
#      **不保证符合我们的 Schema**。而且官方明确要求：提示词里要出现 "json"
#      字样并给一个示例，否则模型可能一直输出空白直到撞上 token 上限，
#      表现为"请求卡住"。⇒ 必须把 Schema 内嵌进提示词（见 `_schema_hint`），
#      并在本地做结构校验（见 `_check_shape`）。
#
#   ③ 官方已知问题：JSON Output 下**偶发返回空 content**。
#      ⇒ 空内容当**可重试**错误，不能当成"模型不会"。
_DEEPSEEK_MAX_RETRY = 2          # 退避重试次数上限（§9.5）


def _backoff(attempt: int) -> float:
    """指数退避 + 抖动。

    抖动不是装饰：429 的含义是"你发得太快"，而一群客户端按固定间隔重试
    会在同一时刻再次撞车，把限流变成自我实现的预言。官方在错误码页
    直接建议"暂时改用别的服务商"，说明它预期客户端会退让。
    """
    return min(8.0, 1.0 * (3 ** attempt)) * (0.5 + random.random())


def _skeleton(schema: dict) -> Any:
    """从 JSON Schema 生成一个"形状正确、值仅示意"的示例对象。

    只用于提示词里的示例 —— 官方要求 json_object 模式必须给示例，
    否则模型可能输出空白直到撞上上限。
    """
    if "enum" in schema:
        return schema["enum"][0]
    t = schema.get("type")
    if t == "object" or "properties" in schema:
        return {k: _skeleton(v) for k, v in (schema.get("properties") or {}).items()}
    if t == "array":
        return [_skeleton(schema.get("items") or {})]
    if t in ("number", "integer"):
        return 0
    if t == "boolean":
        return False
    return ""


def _schema_hint(schema: dict) -> str:
    """把 Schema 内嵌进提示词 —— `json_object` 不提供严格模式，这是唯一的约束手段。

    ⚠️ 英文 "json" 这个词**必须出现**（官方要求），而且要带一个示例。
    少任何一样，模型可能一路输出空白到 token 上限，而错误信息看起来像"请求超时"。
    """
    return (
        "\n\n---\n"
        "## 输出格式（必须严格遵守）\n"
        "只输出一个 JSON 对象，不要任何解释文字，不要 Markdown 代码块标记。\n"
        "字段名、层级、枚举取值必须与下面的 JSON Schema 完全一致：\n\n"
        "```json\n" + json.dumps(schema, ensure_ascii=False, indent=1) + "\n```\n\n"
        "一个形状示例（**值只是占位，不是答案**）：\n\n"
        "```json\n" + json.dumps(_skeleton(schema), ensure_ascii=False, indent=1) + "\n```\n"
    )


def _check_shape(parsed: Any, schema: dict) -> None:
    """本地结构校验：Schema 里的 required 字段必须在，且顶层得是对象。

    ★ 这一层是**云端才需要**的：Ollama 的 `format` 是约束解码，模型在采样时
    就被卡死在 Schema 上；云端只保证"是合法 JSON"，字段可以缺、可以多、
    可以类型不对。缺了字段一路走到 render 里，会变成报告里一个空白小节 ——
    而那种失败看起来像"模型觉得没什么可写"，完全不像错误。

    ⚠️ 刻意**只查 required 与顶层类型**，不做完整校验：
    多一层严格校验就多一个"模型其实答对了、被我们判成不合格"的来源，
    而真正的兜底在 `verify.py`（结论合规闸门）。这里只挡住"结构明显不成形"。
    """
    if not isinstance(parsed, dict):
        raise LLMError(f"模型返回的不是 JSON 对象：{type(parsed).__name__}")
    missing = [k for k in (schema.get("required") or []) if k not in parsed]
    if missing:
        # ⚠️ 用 CloudBadOutput（可重试 + 可回落），不是裸 LLMError —— 见那个类的说明。
        raise CloudBadOutput(f"模型返回的 JSON 缺必需字段：{missing}")


def _deepseek_chat(prompt: str, schema: dict, *, model_id: str, model: str, thinking: bool,
                   timeout: float | None, api_key: str, user_id: str | None,
                   max_tokens: int | None = None) -> tuple[dict, dict]:
    """一次云端调用。**不含重试** —— 重试在调用方（要区分"可重试"与"立刻回落"）。"""
    payload: dict[str, Any] = {
        "model": model,
        # ★ Schema 提示必须放在**最前面**，不能接在末尾。
        #
        #   前缀缓存只认"完全相同的开头"，所以任何固定文本只要排在第一个会变的东西
        #   之后，就**永远拿不到命中** —— 它照样按未命中价计费。
        #   本项目的提示词拼出来是 [系统指令][法条块][用户问题]，从法条块起就开始分叉，
        #   于是排在末尾的 Schema 一直是白花钱的。
        #
        #   实测（2026-10-08，同一批新问题，只换位置）：
        #       末尾：命中  768 token（35%）
        #       前面：命中 1536 token（61%）   ← 那 768 就是这段 Schema+示例
        #   输入侧成本因此降约 43%（单次总成本降约 19%，因为输出占大头）。
        "messages": [{"role": "user", "content": _schema_hint(schema) + prompt}],
        "stream": False,
        "response_format": {"type": "json_object"},
        "max_tokens": max_tokens if max_tokens is not None else config.DEEPSEEK_MAX_TOKENS,
        # ★ 见文件头 ①：默认是开的，非思考档必须显式关掉
        "thinking": {"type": "enabled" if thinking else "disabled"},
    }
    if thinking:
        payload["reasoning_effort"] = "high"
    else:
        # 思考模式下 temperature 完全无效（官方明说传了不报错也不生效），
        # 所以只在非思考档发它 —— 发一个不生效的参数只会让人以为它生效了。
        payload["temperature"] = config.TEMPERATURE
    if user_id:
        payload["user_id"] = user_id

    t0 = time.perf_counter()
    deadline = timeout or config.DEEPSEEK_TIMEOUT
    # ★ 必须自己掐表，**不能只靠 httpx 的 timeout**。
    #
    #   实测踩过：基准测试里有一条请求整整挂了 20 分钟。原因是官方文档里写过、
    #   而这里一开始没接线的那一句 ——
    #     「非流式请求在服务端排队期间会**持续返回空行**（keep-alive）」
    #   而 httpx 的 read timeout 是"每收到一块数据就重新计时"的：服务端一直发空行，
    #   那个 180 秒**永远不会触发**。于是请求一路挂到服务端的 10 分钟上限，
    #   再乘上 3 次重试 —— 单条题就能吃掉半小时。
    #
    #   做法：到点直接 close 掉客户端，让阻塞中的读抛出来。
    #   粗暴，但这是唯一不依赖"对端会不会发数据"的掐表方式。
    aborted = {"hit": False}

    def _abort() -> None:
        aborted["hit"] = True
        try:
            c.close()
        except Exception:  # noqa: BLE001
            pass

    try:
        with _client(deadline, trust_env=True) as c:
            killer = threading.Timer(deadline, _abort)
            killer.start()
            try:
                r = c.post(
                    f"{config.DEEPSEEK_BASE_URL}/chat/completions",
                    json=payload,
                    headers={"Authorization": f"Bearer {api_key}"},
                )
            finally:
                killer.cancel()
    except httpx.TimeoutException as e:
        raise CloudTimeout(f"云端超时（>{deadline:.0f}s）") from e
    except httpx.HTTPError as e:
        if aborted["hit"]:
            # 是我们自己掐的表，不是网络断 —— 报错必须说清是哪种，
            # 否则会被当成"网络不通"，去查错的方向。
            raise CloudTimeout(
                f"云端总时限到了（>{deadline:.0f}s 一个字都没返回），"
                "已主动断开。官方说明：服务端排队期间会一直发空行，"
                "所以这条连接再等下去多半也等不到东西。") from e
        raise CloudUnavailable(f"连不上云端：{e}") from e

    elapsed = time.perf_counter() - t0

    if r.status_code >= 400:
        raise _http_error(r, model_id)

    data = r.json()
    choice = (data.get("choices") or [{}])[0]
    msg = choice.get("message") or {}
    content = msg.get("content") or ""
    finish = choice.get("finish_reason") or ""

    # finish_reason 里有几个 Ollama 完全没有的取值，必须逐个处置（§9.4）
    if finish == "content_filter":
        # 内容被过滤。⚠️ **不可重试**：同一段文字再发一次还是被过滤，
        # 只会多花一次钱。降级并如实说明。
        raise LLMError("云端内容安全策略拦下了这次输出（content_filter），换本地模型重试也无意义")
    if finish in ("insufficient_system_resource", "aborted"):
        raise CloudUnavailable(f"服务端资源不足中断（{finish}）")
    if finish == "length":
        raise TruncatedError(
            f"云端输出被 max_tokens={payload['max_tokens']} 截断，JSON 因此不完整。"
            "这一轮没收住，换个采样通常会正常收尾。\n"
            f"   截断处：…{content[-160:]}"
        )
    if not content.strip():
        # ★ 官方已知问题：JSON Output 下偶发空 content。
        #   必须当**可重试**错误，不能当成"模型不会写 JSON"。
        raise CloudBadOutput("云端返回了空内容（官方已知的偶发问题）")

    try:
        parsed = json.loads(content)
    except json.JSONDecodeError as e:
        # 解析失败同样**可重试**（《方案》§10 清单：「空内容 / 解析失败重试」）。
        raise CloudBadOutput(f"云端未返回合法 JSON：{content[:300]}") from e

    _check_shape(parsed, schema)

    usage = data.get("usage") or {}
    details = usage.get("completion_tokens_details") or {}
    completion = usage.get("completion_tokens") or 0
    prompt_tokens = usage.get("prompt_tokens") or 0
    cache_hit = usage.get("prompt_cache_hit_tokens") or 0
    cache_miss = usage.get("prompt_cache_miss_tokens")
    if cache_miss is None:
        cache_miss = max(0, prompt_tokens - cache_hit)

    meta = {
        "provider": "deepseek",
        "elapsed_s": round(elapsed, 1),
        # 沿用本地那两个字段名，让审计与既有报表不用分两套读法
        "eval_count": completion,
        "prompt_eval_count": prompt_tokens,
        "tok_per_s": round(completion / elapsed, 1) if elapsed > 0 and completion else None,
        "model": data.get("model") or model,
        "done_reason": finish,
        "seed": None,          # 云端无 seed 参数，"输出不可复现"在云侧同样无解
        "thinking": thinking,
        # ---- 云端专有：配额熔断与成本报表的数据源（§9.3③）----
        "prompt_tokens": prompt_tokens,
        "completion_tokens": completion,
        "reasoning_tokens": details.get("reasoning_tokens") or 0,
        "cache_hit_tokens": cache_hit,
        "cache_miss_tokens": cache_miss,
    }
    return parsed, meta


def _http_error(r: httpx.Response, model_id: str) -> LLMError:
    """状态码 → 异常。处置表见《方案》§9.5，每条的"为什么不重试"写在下面。"""
    code = r.status_code
    body = r.text[:300]

    if code == 401:
        # ⚠️ **绝不回显 key**，也不回显请求头。错误里带上 key 的任何片段，
        #   它就会顺着日志、SSE 事件、报告一路漏出去。
        return LLMError(
            f"云端鉴权失败（401）：DEEPSEEK_API_KEY 不对或已失效。"
            f"当前用的是 key 的 sha256 前 8 位 = "
            f"{hashlib.sha256(config.DEEPSEEK_API_KEY.encode()).hexdigest()[:8]}，"
            f"便于对一下是不是配错了那一条。响应：{body}"
        )
    if code == 402:
        return CloudUnavailable("云端余额不足（402），本次自动回落本地模型")
    if code == 429:
        return CloudUnavailable(f"云端限流（429）：{body}")
    if code in (400, 422):
        # 请求体/参数非法 = 我们的代码 bug。**重试没用**，回落本地也只是
        # 把同一个错再犯一次，但本地至少能出结果，所以仍然回落并记审计。
        return CloudUnavailable(f"云端拒绝了这个请求体（{code}）：{body}")
    if code >= 500:
        return CloudUnavailable(f"云端服务端错误（{code}）：{body}")
    return CloudUnavailable(f"云端返回 {code}：{body}")


def _deepseek_with_retry(prompt: str, schema: dict, *, model_id: str, model: str,
                         thinking: bool, timeout: float | None, api_key: str,
                         user_id: str | None) -> tuple[dict, dict]:
    """带退避重试的云端调用。重试**只针对可恢复的失败**（429 / 5xx / 空内容 / 连接抖动）。"""
    last: CloudUnavailable | None = None
    for attempt in range(_DEEPSEEK_MAX_RETRY + 1):
        try:
            return _deepseek_chat(prompt, schema, model_id=model_id, model=model,
                                  thinking=thinking, timeout=timeout, api_key=api_key,
                                  user_id=user_id)
        except CloudTimeout:
            # ★ 超时**不重试**：一条挂满总时限、一个字都没吐的连接，
            #   再等一轮几乎不会变成好事。直接回落本地，让用户尽快拿到结果。
            raise
        except CloudUnavailable as e:
            last = e
            if attempt < _DEEPSEEK_MAX_RETRY:
                wait = _backoff(attempt)
                print(f"[warn] 云端调用失败（第 {attempt + 1} 次），{wait:.1f}s 后重试：{e}")
                time.sleep(wait)
    assert last is not None
    raise last


# ---------------------------------------------------------------------------
# 派发
# ---------------------------------------------------------------------------
def chat_json(
    query: str,
    norms_block: str,
    *,
    model: str | None = None,
    timeout: float | None = None,
    prompt_file=None,
    schema_file=None,
    seed: int | None = None,
    user: str | None = None,
    user_api_key: str | None = None,
) -> tuple[dict, dict]:
    """单次调用，返回 (解析后的 dict, 运行元信息)。

    这是全项目唯一的模型调用入口。`model` 为空时用 `config.MODEL`（本机 7b），
    所以既有调用点一行都不用改。

    `user` 只做一件事：换算成匿名的 `user_id` 传给云端（见 `_user_id`）。
    本地路径完全不使用它。

    `user_api_key` 是"用户自带 key"模式（`LEGAL_ALLOW_USER_KEY=1` 时才可能非空）。
    ⚠️ 它**只进请求头**，不进 meta、不进审计、不进任何返回值 ——
    否则它会顺着报告和 SSE 事件漏给别的客户端。
    """
    prompt = _build_prompt(prompt_file, query, norms_block)
    schema = _load_schema(schema_file)
    mid = model or config.MODEL
    provider, upstream, thinking = resolve_model(mid)

    if provider == "ollama":
        parsed, meta = _ollama_chat(prompt, schema, model=upstream, timeout=timeout, seed=seed)
        meta["requested_model"] = mid
        return parsed, meta

    # ---- 云端 ----
    key = user_api_key or config.DEEPSEEK_API_KEY
    if not key:
        # ★ 没配 key 时**不报错、直接回落本地**：配置缺失是部署状态，不是这次
        #   请求的错。报错会让人以为是自己的问题；静默回落又不诚实 ——
        #   所以回落后把原因写进 meta，报告和 SSE 都会显式说明。
        if provider == "deepseek" and not config.CLOUD_FALLBACK:
            raise LLMError("未配置 DEEPSEEK_API_KEY，且已禁用自动回落（LEGAL_CLOUD_FALLBACK=0）")
        parsed, meta = _ollama_chat(prompt, schema,
                                    model=None if model is None else config.MODEL,
                                    timeout=None, seed=seed)
        meta["requested_model"] = mid
        meta["degraded"] = {"from": mid, "reason": "服务端未配置 DEEPSEEK_API_KEY"}
        return parsed, meta

    try:
        parsed, meta = _deepseek_with_retry(
            prompt, schema, model_id=mid, model=upstream, thinking=thinking,
            timeout=timeout, api_key=key, user_id=_user_id(user),
        )
    except CloudUnavailable as e:
        if not config.CLOUD_FALLBACK:
            raise
        # ★ 自动回落本地，但**必须显式说明**（《方案》§8.2④）：
        #   "静默换模型比不换更糟" —— 用户以为在用云端强模型，
        #   实际拿到的是 7b 的输出，而两者在"答得反"上的表现差得很远。
        print(f"[warn] 云端不可用，回落本地模型：{e}")
        try:
            parsed, meta = _ollama_chat(prompt, schema, model=None, timeout=None, seed=seed)
        except LLMError as local_err:
            # ★ 两条都失败了。**必须把云端那一条一起报出来** ——
            #   只报本地的话（"连不上 Ollama"），用户会去启 Ollama，
            #   而真正的原因（余额不足 / key 失效 / 被限流）一个字都没出现，
            #   启完 Ollama 再来一次，还是同样的失败。
            raise LLMError(
                f"云端不可用：{e}\n"
                f"   回落本地（{config.MODEL}）也失败：{local_err}\n"
                "   两条都要处理：先解决云端那条（多数情况下它才是根因），"
                "本机那条是兜底。"
            ) from e
        meta["requested_model"] = mid
        meta["degraded"] = {"from": mid, "reason": str(e)[:200]}

    meta["requested_model"] = mid
    return parsed, meta
