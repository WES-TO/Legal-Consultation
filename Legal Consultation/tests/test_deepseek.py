r"""云侧（DeepSeek）provider 的回归网 —— **不需要真 key，也不出本机**。

跑法：
    .\.venv\Scripts\python.exe -m tests.test_deepseek

做法：起一个本机桩服务冒充 `/chat/completions`，把 `config.DEEPSEEK_BASE_URL`
指过去。这样能验的东西比"能不能连通"多得多：

  · **发出去的请求体**（这是重点）—— 思考档有没有显式关掉、有没有混进
    云端不认的参数、提示词里有没有按官方要求带上 "json" 和示例；
  · **响应分支** —— finish_reason 的四种取值、空 content、缺字段，各自该抛什么；
  · **错误码处置** —— 401 不泄漏 key、402 回落、429 退避重试。

⚠️ 真云调用**验不了**的两件事，别在这里假装验过：
    · 真实计费字段的数值（我只验"字段被读出来并进了 meta"）
    · 上下文缓存命中率（要用真实 usage 累计）
"""
from __future__ import annotations

import json
import os
import time
import pathlib
import sys
import threading
from collections import deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))

# ★ 必须在 import httpx 之前设：桩服务在 127.0.0.1 上，而云端那一支是 trust_env=True
#   （本机装着 mitmproxy，云端确实可能要走代理）。不绕开的话这个测试会去连代理。
os.environ.setdefault("NO_PROXY", "127.0.0.1,localhost")
os.environ.setdefault("no_proxy", "127.0.0.1,localhost")

from mvp import config, llm  # noqa: E402

PASS, FAIL = "✅", "❌"
_failures: list[str] = []


def ck(name: str, cond: bool, extra: str = "") -> None:
    print(f"{PASS if cond else FAIL} {name}" + (f"  {extra}" if extra else ""))
    if not cond:
        _failures.append(name)


# ---------------------------------------------------------------------------
# 桩服务
# ---------------------------------------------------------------------------
class _Handler(BaseHTTPRequestHandler):
    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(n)
        STUB.seen.append({
            "path": self.path,
            "auth": self.headers.get("Authorization"),
            "body": json.loads(raw.decode("utf-8")),
        })
        spec = STUB.queue.popleft() if STUB.queue else {"ok": _ok_body()}

        if spec.get("hang"):
            # ★ 复刻官方文档里那条：非流式请求在服务端排队期间**持续返回空行**。
            #   没有 Content-Length（HTTP/1.0 下由"连接关闭"定界），
            #   所以客户端会一直等 —— 而这正是 httpx 的 read timeout
            #   被"每收到一块就重置"坑掉的那种情形。
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            try:
                while True:
                    self.wfile.write(b" ")
                    self.wfile.flush()
                    time.sleep(0.2)
            except Exception:      # 客户端断开 → 写失败 → 收工
                return

        if "code" in spec:
            body = json.dumps({"error": {"message": spec.get("message", "stub")}}).encode()
            self.send_response(spec["code"])
        else:
            body = json.dumps(spec.get("ok", _ok_body()), ensure_ascii=False).encode()
            self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *a):
        pass


class _Stub:
    def __init__(self) -> None:
        self.queue: deque = deque()
        self.seen: list[dict] = []
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        self.port = self.httpd.server_address[1]
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()

    def base_url(self) -> str:
        return f"http://127.0.0.1:{self.port}"


STUB = _Stub()


def _ok_body(finish="stop", content=None, usage=None):
    if content is None:
        content = json.dumps({"facts": [], "cited_ids": [], "elements": [], "issues": [],
                              "conclusion": "桩输出", "need_to_ask": [], "confidence": "中"},
                             ensure_ascii=False)
    return {
        "model": "deepseek-flash",
        "choices": [{"finish_reason": finish, "message": {"content": content}}],
        "usage": usage or {"prompt_tokens": 3300, "completion_tokens": 700,
                           "completion_tokens_details": {"reasoning_tokens": 0},
                           "prompt_cache_hit_tokens": 1200,
                           "prompt_cache_miss_tokens": 2100},
    }


def call(mid="deepseek/deepseek-flash", **kw):
    return llm.chat_json("我被辞退了", "【法条块】", model=mid, **kw)


# ---------------------------------------------------------------------------
def test_request_shape() -> None:
    """★ 发出去的请求体 —— 这是桩服务能验、而真云联调最难看出来的部分。"""
    STUB.queue.clear()
    STUB.seen.clear()
    STUB.queue.append({"ok": _ok_body()})
    llm.chat_json("我被辞退了，公司不给补偿", "【劳动合同法第 47 条】",
                  model="deepseek/deepseek-flash", user="张三")
    req = STUB.seen[-1]
    body = req["body"]

    ck("走的是 /chat/completions", req["path"].endswith("/chat/completions"), req["path"])
    ck("带 Bearer 鉴权头", (req["auth"] or "").startswith("Bearer "))
    ck("★ 非思考档显式关闭思考模式（默认是开的，不关会又慢又贵）",
       body.get("thinking") == {"type": "disabled"}, str(body.get("thinking")))
    ck("非思考档发 temperature", body.get("temperature") == config.TEMPERATURE,
       str(body.get("temperature")))
    ck("用 json_object（云端没有严格模式）",
       body.get("response_format") == {"type": "json_object"}, str(body.get("response_format")))
    ck("max_tokens 按成本闸门封顶", body.get("max_tokens") == config.DEEPSEEK_MAX_TOKENS,
       str(body.get("max_tokens")))
    ck("★ 不夹带 Ollama 专有参数（num_ctx / keep_alive / options）",
       not ({"num_ctx", "keep_alive", "options", "format"} & set(body)),
       str(sorted(set(body) & {"num_ctx", "keep_alive", "options", "format"})))
    ck("★ 不发 seed（云端根本没有这个参数）", "seed" not in body)
    ck("★ user_id 是匿名哈希，不含人名",
       body.get("user_id") == llm._user_id("张三") and "张" not in str(body.get("user_id")),
       str(body.get("user_id")))

    prompt = body["messages"][0]["content"]
    ck("提示词里有法条块与问题", "劳动合同法第 47 条" in prompt and "不给补偿" in prompt)
    ck("★ 提示词里出现 json 字样（官方硬要求）", "json" in prompt.lower())
    ck("★ 提示词里内嵌了 Schema（json_object 不保证符合 Schema）",
       '"cited_ids"' in prompt and '"confidence"' in prompt)
    ck("提示词里有形状示例", prompt.count("```json") >= 2, f'{prompt.count("```json")} 段')


def test_thinking_mode() -> None:
    STUB.queue.clear()
    STUB.seen.clear()
    STUB.queue.append({"ok": _ok_body()})
    call("deepseek/deepseek-flash-thinking")
    body = STUB.seen[-1]["body"]
    ck("思考档发 enabled", body.get("thinking") == {"type": "enabled"}, str(body.get("thinking")))
    ck("思考档带 reasoning_effort", body.get("reasoning_effort") == "high",
       str(body.get("reasoning_effort")))
    ck("★ 思考档**不发** temperature（官方说传了不报错也不生效，发它只会误导）",
       "temperature" not in body)


def test_meta_fields() -> None:
    STUB.queue.clear()
    STUB.seen.clear()
    STUB.queue.append({"ok": _ok_body()})
    parsed, meta = call()
    ck("解析出结论", parsed.get("conclusion") == "桩输出", str(parsed.get("conclusion")))
    ck("provider 记为 deepseek", meta.get("provider") == "deepseek")
    ck("model 记的是上游名", meta.get("model") == "deepseek-flash", str(meta.get("model")))
    for k in ("prompt_tokens", "completion_tokens", "reasoning_tokens",
              "cache_hit_tokens", "cache_miss_tokens"):
        ck(f"meta 带 {k}", k in meta, str(meta.get(k)))
    ck("缓存字段读数正确", meta["cache_hit_tokens"] == 1200 and meta["cache_miss_tokens"] == 2100)
    ck("沿用本地那两个计数名（审计一套读法）",
       meta.get("prompt_eval_count") == 3300 and meta.get("eval_count") == 700)


def test_finish_reasons() -> None:
    STUB.queue.clear()
    STUB.queue.append({"ok": _ok_body(finish="length", content='{"facts": [')})
    try:
        call()
        ck("length → TruncatedError", False, "没有抛")
    except llm.TruncatedError as e:
        ck("★ length 映射到 TruncatedError（复用 analyse.py 已有的重试）", True,
           str(e)[:50])
    except Exception as e:  # noqa: BLE001
        ck("★ length 映射到 TruncatedError", False, f"抛的是 {type(e).__name__}")

    STUB.queue.clear()
    STUB.queue.append({"ok": _ok_body(finish="content_filter", content="")})
    try:
        call()
        ck("content_filter 必须报错", False, "没有抛")
    except llm.TruncatedError:
        ck("content_filter **不可重试**、也不该当成截断", False, "被映射成了 TruncatedError")
    except llm.CloudUnavailable:
        ck("content_filter 不可重试（不该回落）", False, "被当成可回落")
    except llm.LLMError as e:
        ck("★ content_filter → 普通 LLMError（重试无意义）", "content_filter" in str(e),
           str(e)[:50])

    # ⚠️ 要排满**重试次数 + 1** 份：只排一份的话，第二次请求会吃到桩服务的默认
    #    成功响应，于是"没抛异常"——那是测试写错了，不是代码对了。
    STUB.queue.clear()
    for _ in range(llm._DEEPSEEK_MAX_RETRY + 1):
        STUB.queue.append({"ok": _ok_body(finish="insufficient_system_resource", content="")})
    # ★ 重试耗尽后走的是"回落本地"这条路。这里**必须显式打桩让本地也失败** ——
    #   靠"本机恰好没开 Ollama"来构造这个场景是不行的：Ollama 一开着，
    #   回落就成功了、根本不抛，用例会红。**测试不能依赖环境的偶然状态。**
    #
    #   要验的是这条信息：只报"连不上 Ollama"会把人引去启 Ollama，
    #   而真正的原因（云端那条）一个字都没提。
    real_chat = llm._ollama_chat
    llm._ollama_chat = lambda *a, **k: (_ for _ in ()).throw(
        llm.LLMError("连不上 Ollama（测试桩）"))
    try:
        call()
        ck("insufficient_system_resource 应可重试", False, "没有抛")
    except llm.LLMError as e:
        msg = str(e)
        ck("★ 云端失败 + 本地也失败时，**两条原因都要报**",
           "服务端资源不足中断" in msg and "回落本地" in msg, msg.replace("\n", " ")[:100])
    finally:
        llm._ollama_chat = real_chat


def test_empty_content_retries() -> None:
    """★ 官方已知问题：JSON Output 下偶发空 content。必须当可重试。"""
    STUB.queue.clear()
    STUB.seen.clear()
    STUB.queue.append({"ok": _ok_body(content="   ")})
    STUB.queue.append({"ok": _ok_body()})
    parsed, meta = call()
    ck("★ 空内容被重试并最终成功", parsed.get("conclusion") == "桩输出",
       f"共请求 {len(STUB.seen)} 次")
    ck("确实重试了（发了两次）", len(STUB.seen) == 2, str(len(STUB.seen)))


def test_retry_on_429_then_success() -> None:
    STUB.queue.clear()
    STUB.seen.clear()
    STUB.queue.append({"code": 429, "message": "rate limited"})
    STUB.queue.append({"ok": _ok_body()})
    parsed, _ = call()
    ck("★ 429 退避重试后成功", parsed.get("conclusion") == "桩输出", f"发了 {len(STUB.seen)} 次")


def test_missing_required_field() -> None:
    """云端只保证"是合法 JSON"，不保证字段齐 —— 本地必须自己查。"""
    STUB.queue.clear()
    STUB.queue.append({"ok": _ok_body(content='{"facts": []}')})
    try:
        call()
        ck("缺必需字段要报错", False, "没有抛")
    except llm.LLMError as e:
        ck("★ 缺 required 字段 → LLMError（而不是一路走到报告里变成空白小节）",
           "缺必需字段" in str(e), str(e)[:60])


def test_auth_error_hides_key() -> None:
    """★ key 绝不能出现在任何会外泄的字符串里（日志 / SSE / 报告）。"""
    STUB.queue.clear()
    STUB.queue.append({"code": 401, "message": "Authentication Fails"})
    fake = "sk-THIS-MUST-NOT-LEAK-0123456789"
    real = config.DEEPSEEK_API_KEY
    config.DEEPSEEK_API_KEY = fake
    try:
        call()
        ck("401 要报错", False, "没有抛")
    except llm.LLMError as e:
        msg = str(e)
        ck("★ 401 的错误信息里**不含 key**", fake not in msg, msg[:90])
        ck("401 提示去查 DEEPSEEK_API_KEY", "DEEPSEEK_API_KEY" in msg)
    finally:
        config.DEEPSEEK_API_KEY = real


def test_fallback_to_local() -> None:
    """★ 云端挂了要回落本地，而且**必须留下降级的痕迹**。"""
    STUB.queue.clear()
    # 同上：重试要真的耗尽，才会走到回落那一步
    for _ in range(llm._DEEPSEEK_MAX_RETRY + 1):
        STUB.queue.append({"code": 402, "message": "Insufficient Balance"})

    called = {}

    def fake_ollama(prompt, schema, **kw):
        called["yes"] = True
        return {"conclusion": "本地兜底"}, {"provider": "ollama", "model": "qwen2.5:7b-instruct",
                                            "elapsed_s": 1.0, "eval_count": 5}

    real_key, real_chat = config.DEEPSEEK_API_KEY, llm._ollama_chat
    config.DEEPSEEK_API_KEY = "sk-fake"
    llm._ollama_chat = fake_ollama
    try:
        parsed, meta = call()
        ck("402 → 回落到本地", called.get("yes") and parsed["conclusion"] == "本地兜底")
        ck("★ meta 里留下 degraded（报告要写明「已降级」）",
           bool(meta.get("degraded")), str(meta.get("degraded"))[:70])
        ck("degraded.from 记的是**用户选的那个**",
           meta["degraded"]["from"] == "deepseek/deepseek-flash")
        ck("model 记的是**实际用的那个**", meta["model"] == "qwen2.5:7b-instruct")
        ck("requested_model 也留着", meta.get("requested_model") == "deepseek/deepseek-flash")
    finally:
        config.DEEPSEEK_API_KEY, llm._ollama_chat = real_key, real_chat


def test_no_key_falls_back() -> None:
    """没配 key 时：不报错、回落本地，并说明原因。"""
    called = {}

    def fake_ollama(prompt, schema, **kw):
        called["yes"] = True
        return {}, {"provider": "ollama", "model": "qwen2.5:7b-instruct", "elapsed_s": 1.0}

    real_key, real_chat = config.DEEPSEEK_API_KEY, llm._ollama_chat
    config.DEEPSEEK_API_KEY = ""
    llm._ollama_chat = fake_ollama
    try:
        _, meta = call()
        ck("★ 没配 key → 回落本地而不是报错", called.get("yes") is True)
        ck("原因写清楚了", "DEEPSEEK_API_KEY" in meta["degraded"]["reason"],
           meta["degraded"]["reason"])
    finally:
        config.DEEPSEEK_API_KEY, llm._ollama_chat = real_key, real_chat


def test_hanging_request_is_aborted() -> None:
    r"""★ 挂住的连接必须被**墙钟**掐掉，不能只靠 httpx 的 timeout。

    实测踩过：基准测试里一条请求整整挂了 20 分钟。原因是官方文档写过、
    而代码一开始没接线的那句 —— 服务端排队期间**持续返回空行**，
    而 httpx 的 read timeout 每收到一块数据就重新计时，于是那个"180 秒"
    永远不会触发，请求一路挂到服务端的 10 分钟上限（再乘 3 次重试）。
    """
    STUB.queue.clear()
    STUB.seen.clear()
    STUB.queue.append({"hang": True})

    real_chat, real_to = llm._ollama_chat, config.DEEPSEEK_TIMEOUT
    llm._ollama_chat = lambda *a, **k: (_ for _ in ()).throw(llm.LLMError("桩：本地不可用"))
    config.DEEPSEEK_TIMEOUT = 2.0
    t0 = time.perf_counter()
    try:
        call()
        ck("挂住的连接要报错", False, "居然正常返回了")
    except llm.LLMError as e:
        dt = time.perf_counter() - t0
        ck("★ 2 秒的总时限真的生效了（不是一直挂着）", dt < 8, f"实际 {dt:.1f}s")
        ck("报错说清是「总时限到了」，不是「网络不通」",
           "总时限" in str(e), str(e)[:80])
        ck("只发了一次（超时**不重试**，直接回落）", len(STUB.seen) == 1,
           f"发了 {len(STUB.seen)} 次")
    finally:
        llm._ollama_chat, config.DEEPSEEK_TIMEOUT = real_chat, real_to


def test_report_header_marks_degradation() -> None:
    """★ 降级必须写进**报告本身**，不能只在日志里。"""
    from mvp import render
    meta = {"model": "qwen2.5:7b-instruct", "provider": "ollama", "elapsed_s": 46.0,
            "degraded": {"from": "deepseek/deepseek-flash", "reason": "云端余额不足（402）"}}
    h = render._header(meta)
    ck("报告头里出现「已降级」", "已降级" in h)
    ck("写明了原本要用哪个模型", "deepseek/deepseek-flash" in h)
    ck("写明了实际用哪个模型", "qwen2.5:7b-instruct" in h)
    ck("提醒按实际模型的能力理解", "不要按你选的那一档理解" in h)
    ck("没降级时**不出现**这段话",
       "已降级" not in render._header({"model": "x", "elapsed_s": 1.0}))


def test_thinking_marker_in_header() -> None:
    """★ 思考档必须在报告里标出来。

    两个档的**上游模型名是一样的**（都叫 deepseek-v4-pro），
    而实测差了 4 倍以上：同一句话非思考 8.9s、思考 38.4s（烧了 2407
    个推理 token）。不标的话，读报告的人看到一个慢得离谱的耗时，
    **根本无从得知原因** —— 而推理 token 同样计费。

    条例来自机主真实遇到的一次：他选了 pro-thinking 问了一句话，
    等了 38.4 秒，而报告上只写着 "deepseek-v4-pro"。
    """
    from mvp import render
    think = render._header({"model": "deepseek-v4-pro", "provider": "deepseek",
                            "elapsed_s": 38.4, "thinking": True})
    plain = render._header({"model": "deepseek-v4-pro", "provider": "deepseek",
                            "elapsed_s": 8.9, "thinking": False})
    ck("★ 思考档在报告头里有标记", "思考档" in think)
    ck("非思考档没有这个标记", "思考档" not in plain)
    ck("两个档的模型名确实一样（所以必须靠这个标记区分）",
       "deepseek-v4-pro" in think and "deepseek-v4-pro" in plain)
    # 本地路径不应该出现这个标记（它根本没有思考档）。
    local = render._header({"model": "qwen2.5:7b-instruct", "elapsed_s": 47.0})
    ck("本地报告不出现思考档标记", "思考档" not in local)


def test_unknown_provider() -> None:
    try:
        llm.resolve_model("openai/gpt-5")
        ck("未知前缀要报错", False, "没有抛")
    except llm.LLMError as e:
        ck("★ 未知 provider 前缀 → 明确报错（而不是当成 Ollama 模型名发过去）",
           "未知的模型前缀" in str(e), str(e)[:60])


def main() -> int:
    print("=" * 64)
    print("云侧 provider · 回归网（桩服务，不出本机）")
    print("=" * 64)

    real_base = config.DEEPSEEK_BASE_URL
    real_backoff, real_key = llm._backoff, config.DEEPSEEK_API_KEY
    config.DEEPSEEK_BASE_URL = STUB.base_url()
    config.DEEPSEEK_API_KEY = "sk-stub"
    llm._backoff = lambda attempt: 0.0        # 测试里不等退避
    try:
        test_request_shape()
        test_thinking_mode()
        test_meta_fields()
        test_finish_reasons()
        test_empty_content_retries()
        test_retry_on_429_then_success()
        test_missing_required_field()
        test_auth_error_hides_key()
        test_fallback_to_local()
        test_no_key_falls_back()
        test_hanging_request_is_aborted()
        test_report_header_marks_degradation()
        test_thinking_marker_in_header()
        test_unknown_provider()
    finally:
        config.DEEPSEEK_BASE_URL = real_base
        config.DEEPSEEK_API_KEY = real_key
        llm._backoff = real_backoff
        STUB.httpd.shutdown()

    print("-" * 64)
    if _failures:
        print(f"{FAIL} 失败 {len(_failures)} 项：{_failures}")
        return 1
    print(f"{PASS} 全部通过")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
