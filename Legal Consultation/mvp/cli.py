"""命令行入口。

用法：
    python -m mvp.cli "我的问题……"
    python -m mvp.cli -f question.txt
    python -m mvp.cli              # 交互模式
    python -m mvp.cli --check       # 只做环境自检，不调模型
    python -m mvp.cli --search "催告 返还"   # 只看检索结果，不调模型
"""
from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

from . import analyse as A
from . import config, llm, mode_detect, modes
from .norms import Retriever


def _build_retrievers() -> dict[str, Retriever]:
    """把两个模式的检索器都建好。

    两个库都不大（115 / 505 条），启动时一次建好比按需懒加载简单，
    而且自动判定模式时本来就需要两边都能试。
    """
    out: dict[str, Retriever] = {}
    for m in modes.all_modes():
        try:
            out[m.key] = Retriever(m.norms_file, tuning=m.tuning)
        except Exception as e:  # noqa: BLE001 —— 缺一个库不该让整个程序起不来
            print(f"⚠️  {m.label}法条库加载失败（{m.key}）：{e}")
    if "civil" not in out:
        raise RuntimeError("民事法条库加载失败，无法继续。")
    return out


def _banner(retrievers: dict[str, Retriever]) -> None:
    ok, ver = config.python_version_ok()
    for key, r in retrievers.items():
        m = modes.get(key)
        print(f"✅ {m.label}法条库：{len(r.norms)} 条")
    print(f"{'✅' if ok else '⚠️ '} Python {ver}（阶段一需 3.11~3.14，文档推荐 3.12）")
    print(f"   模型：{config.MODEL}　Ollama：{config.OLLAMA_HOST}")


def _lib_mtimes() -> tuple[float, ...]:
    """各法条库的最后修改时间，用于检测"边聊边改库"。"""
    stamps = []
    for m in modes.all_modes():
        try:
            stamps.append(m.norms_file.stat().st_mtime)
        except OSError:
            stamps.append(0.0)
    return tuple(stamps)


def _code_stamp() -> float:
    """mvp/ 下所有 .py 的最新修改时间。

    用途：检测"改了代码但还在用旧会话"。
    Python 的模块一旦 import 就固定了，改代码**必须重启进程**才生效；
    而在交互模式下这不像改法条库那样自动重载 —— 用户会困惑于
    "我明明加好了刑事模式，怎么还是老一套"。
    实测这个坑踩过两次（一次是扩库后、一次是加刑事模式后），所以加个提醒。
    """
    newest = 0.0
    try:
        for p in Path(__file__).parent.glob("*.py"):
            try:
                newest = max(newest, p.stat().st_mtime)
            except OSError:
                pass
    except OSError:
        pass
    return newest


def _pick_mode(
    query: str,
    retrievers: dict[str, Retriever],
    forced: str | None,
) -> tuple[modes.Mode, mode_detect.Decision]:
    """决定这次走民事 / 刑事 / 程序。

    forced 非空时不猜，直接用用户指定的模式（但照样打印一行说明）。
    """
    if forced and forced != "auto":
        m = modes.get(forced)
        return m, mode_detect.Decision(m.key, 0, f"由 --mode {forced} 指定")

    d = mode_detect.detect(query)
    # 第二意见：判定的那边检索不出来、别处出得来，就改判。
    # 关键词是字面匹配，「商标被抢注」这类会失手；检索闸门更接近事实。
    # 每个**已加载**的模式都跑一次，未加载的记为 False（不影响判定）。
    ok = {
        key: bool(r.search(query))
        for key, r in retrievers.items()
    }
    d = mode_detect.refine_by_retrieval(d, ok=ok)

    if d.mode not in retrievers:      # 该模式的库没加载成功
        d = mode_detect.Decision(
            "civil", d.score, d.reason + f"（{d.mode} 库不可用，回落民事）")
    return modes.get(d.mode), d


def check_ollama(*, strict: bool = True) -> bool:
    h = llm.health()
    if not h["ok"]:
        print(f"❌ 连不上 Ollama：{h['error']}")
        print("   请确认 Ollama 正在运行（任务栏托盘图标），然后重试。")
        print("   安装：winget install --id Ollama.Ollama -e")
        if strict:
            sys.exit(1)
        return False

    models = h["models"]
    if not models:
        print("⚠️  Ollama 在跑，但一个模型都没装。")
        print(f"   请运行：ollama pull {config.MODEL}")
        if strict:
            sys.exit(1)
        return False

    if not llm.has_model():
        print(f"⚠️  本地没有找到模型 {config.MODEL}")
        print(f"   已安装：{', '.join(models)}")
        print(f"   请运行：ollama pull {config.MODEL}　"
              f"或用 --model 指定已装的模型")
        if strict:
            sys.exit(1)
        return False

    print(f"✅ Ollama 正常，已装模型：{', '.join(models)}")
    print(f"   本次将使用：{config.MODEL}")
    return True


def run_once(
    query: str,
    retriever: Retriever,
    *,
    model: str | None = None,
    mode=None,
    seed: int | None = None,
    document: bool = False,
) -> None:
    label = getattr(mode, "label", "民事")
    kind = "长文档" if document else "提问"
    print(f"\n⏳ 正在分析（{label}模式 / {kind}，模型 {model or config.MODEL}）…\n")
    t0 = time.perf_counter()
    try:
        res = A.analyse(query, retriever, model=model, mode=mode, seed=seed,
                        document=document)
    except Exception as e:  # noqa: BLE001 —— CLI 层兜底，不让栈信息糊屏
        print(f"❌ 分析失败：{e}")
        return

    print(res.markdown)
    print(f"\n[总耗时 {time.perf_counter() - t0:.1f}s]　校验：{res.verdict.summary}")

    path = A.save(res, query, mode=mode)
    print(f"[报告已保存] {path}")


def _looks_like_file(s: str) -> bool:
    """判断一个字符串像不像文件路径（给 -Search 用）。

    判据刻意保守：必须是**已存在的文件**。否则用户搜"合同纠纷.pdf"这种
    带后缀的问题串会被当成路径去读，报一个莫名其妙的"找不到文件"。
    """
    from pathlib import Path
    p = Path(s)
    return len(s) < 260 and p.exists() and p.is_file()


def _load_file(path: str) -> tuple[str, bool]:
    """读 -File / -Search 传进来的文件，返回 (正文, 是否长文档)。

    长文档 = 走了 `docparse`（PDF/Word），或者纯文本但**足够长**。
    两者下游都要走分块检索 + 上下文预算：
      · 一篇 3000 字的判决按"一句话提问"处理，效果会明显变差；
      · 而一句 20 字的 .txt 提问不该被当成长文档，否则白付一份检索开销。

    ⚠️ 解析失败**直接退出**并打印可操作的提示（docparse 抛的 DocError
       消息本来就是写给用户看的），不往下走 —— 拿半截文本去分析比报错更糟。
    """
    from pathlib import Path

    from . import docparse

    p = Path(path)
    if docparse.is_document(p):
        try:
            d = docparse.extract(p)
        except docparse.DocError as e:
            print(f"❌ 读不了这个文件：\n{e}")
            raise SystemExit(1) from e
        print(f"📄 已解析：{d.source}　{d.stats()}")
        for w in d.warnings:
            print(f"   ⚠️ {w}")
        return d.text, True

    if p.suffix.lower() in docparse.KNOWN_UNSUPPORTED:
        print(f"❌ 暂不支持 {p.suffix}：{docparse.KNOWN_UNSUPPORTED[p.suffix.lower()]}")
        raise SystemExit(1)

    text = open(p, encoding="utf-8").read().strip()
    # 纯文本够长也按长文档办 —— 很多判决就是从 PDF 转存成 txt 的
    return text, len(text) > 1000


def run_search(query: str, retriever: Retriever, mode=None, *,
               document: bool = False) -> None:
    """离线自检：只跑检索，不碰模型。

    这是扩库时的主力工具 —— 秒回、免费，一眼看出某个领域现在能不能召回。
    因此显示**原始分数**并标出是否过门槛，而不是只列过筛的结果：
    被拒时你需要看到"差多少"，才知道是调库还是调阈值。

    document=True 时走**分块联合召回**（把长文切成若干段各自打分取最大），
    与 `-File` 分析时的检索口径保持一致 —— 否则自检看到的分数会和
    真正分析时不一样，那自检就失去意义了。
    """
    if document:
        scored = retriever.search_scored_document(query, k=retriever.tuning.top_k * 2)
    else:
        scored = retriever.search_scored(query)
    thr = retriever.tuning.min_relevance
    passed = [x for x in scored if x[1] >= thr]
    label = getattr(mode, "label", "民事")

    head = (f"（文档，切成 {len(retriever.chunk_text(query))} 块后联合召回）"
            if document else query)
    print(f"\n查询：{head}")
    print(f"模式：{label}　门槛：{thr:g}　"
          f"最高分：{scored[0][1] if scored else 0.0:.1f}\n")

    if not passed:
        areas = "、".join(sorted({n.short for n in retriever.norms}))
        print(f"⚠️  全部低于门槛 —— 本系统会拒绝作答（这是设计如此，不是故障）。")
        print(f"   当前收录：{areas}（共 {len(retriever.norms)} 条）")
        print(f"   需扩展：往对应 data/norms/*.jsonl 加条文\n")
        print("原始候选（仅作诊断）：")
        for _n, s in scored[:5]:
            print(f"   {s:6.1f}  [{_n.id}] 《{_n.short}》{_n.no}")
        return

    print(f"✅ 过门槛 {len(passed)} 条：\n")
    for i, (n, s) in enumerate(passed, 1):
        charge = f"【{n.charge}】" if getattr(n, "charge", None) else ""
        print(f"{i:2}. [{s:5.1f}] [{n.id}] 《{n.short}》{n.no} {charge}")
        print(f"    {n.text[:70]}{'…' if len(n.text) > 70 else ''}")

    # 关联条文不靠分数进来，所以上面那张表看不到它们 ——
    # 但 analyse 走的是 search()，实际会把它们喂给模型。
    # 诊断输出必须和实际一致，否则调库时会看着 6 条以为模型也只看到 6 条。
    scored_ids = {n.id for n, _ in passed}
    extra = [n for n in retriever.search(query) if n.id not in scored_ids]
    if extra:
        print(f"\n+ 关联条文 {len(extra)} 条（由命中条文声明，不经分数门槛，"
              f"实际会一并给模型）：")
        for n in extra:
            charge = f"【{n.charge}】" if getattr(n, "charge", None) else ""
            print(f"    [{n.id}] 《{n.short}》{n.no} {charge}")
            print(f"    {n.text[:70]}{'…' if len(n.text) > 70 else ''}")


def run_check(retrievers: dict[str, Retriever]) -> None:
    print("\n---- 离线自检 ----")
    probes = {
        "civil": "去年3月我借给朋友10万，说好3个月还，到现在没还，只有转账记录和催款微信",
        "criminal": "甲开车在地下车库撞死一个睡觉的保洁阿姨，如何定性",
    }
    for key, r in retrievers.items():
        m = modes.get(key)
        probe = probes.get(key, "")
        hits = r.search(probe)
        print(f"{m.label}库检索探针命中 {len(hits)} 条：{[n.id for n in hits][:6]}")
    print("\n---- Ollama ----")
    check_ollama(strict=False)

    # 云侧**只报配置，不探网络** —— 没配 key 时联网也只会拿一个 401，
    # 而"没配 key"和"网络不通"对用户是两件事，混报会让人去查网络。
    print("\n---- 云端 ----")
    c = llm.cloud_status()
    if c["ok"]:
        print(f"✅ 已配置（{c['base']}），可用模型：{', '.join(c['models'])}")
    else:
        print(f"— 未配置：{c['error']}")
        print("   本地模型不受影响；要用云端请设 DEEPSEEK_API_KEY")


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(
        prog="python -m mvp.cli",
        description="法律咨询三段论分析（Windows 本机 MVP）",
    )
    ap.add_argument("query", nargs="*", help="咨询内容")
    # 同时接受 -File / -Search 这类 PowerShell 写法与 --file / --search 这类
    # GNU 写法。run.ps1 用自己的开关，run.bat 原样转发给 argparse，
    # 只认一种就会让两个 shell 的命令不一样 —— 这里统一掉。
    ap.add_argument("-f", "-File", "--file", dest="file",
                    help="从 UTF-8 文本文件读取咨询内容")
    ap.add_argument("-Model", "--model", dest="model", help="覆盖默认模型")
    ap.add_argument("-Search", "--search", dest="search", metavar="Q",
                    help="只做检索自检，不调用模型")
    ap.add_argument("-Check", "--check", dest="check", action="store_true",
                    help="环境自检后退出")
    ap.add_argument("-NoOllamaCheck", "--no-ollama-check", dest="no_ollama_check",
                    action="store_true", help="跳过启动前的 Ollama 检查")
    # ⚠️ 选项从**模式注册表**派生，不写死。
    # 原先写死成 ["auto","civil","criminal"]，加程序档时只改了 api.py 和前端，
    # 漏了这里 —— 结果命令行**没法指定程序模式**，而且 `--help` 里也看不到它。
    # 从 all_modes() 取就不会再漏：新增模式只改 modes.py 一处。
    ap.add_argument("-Mode", "--mode", dest="mode", default="auto",
                    choices=["auto"] + [m.key for m in modes.all_modes()],
                    help="分析模式。auto=按问题自动判定（默认）")
    ap.add_argument("-Seed", "--seed", dest="seed", type=int, default=None,
                    help="采样种子。注意：带 JSON Schema 输出时 seed 无法复现结果，"
                         "实测每次跑都不一样，详见 config.SEED 的说明")
    args = ap.parse_args(argv)

    if args.model:
        config.MODEL = args.model  # type: ignore[misc]

    retrievers = _build_retrievers()
    _banner(retrievers)

    if args.check:
        run_check(retrievers)
        return

    if args.search:
        # -Search 的值既可以是问题，**也可以是一个文档路径** ——
        # 扩库时要能量"这篇判决落在库里哪些条文上"，跟量问题一样常用。
        text, is_doc = _load_file(args.search) if _looks_like_file(args.search) \
            else (args.search, False)
        forced = None if args.mode == "auto" else args.mode
        m, d = _pick_mode(text, retrievers, forced)
        print(f"🧭 识别为：{m.label}　（{d.reason}）")
        run_search(text, retrievers[m.key], m, document=is_doc)
        return

    if not args.no_ollama_check:
        # ★ 云端模型**不需要**本机 Ollama 在跑 —— 只有"回落兜底"才需要它。
        #   所以这里不能沿用那个会 sys.exit(1) 的严格版：
        #   把"兜底没了"报成"不能跑"，会让人以为云端也用不了，
        #   而实际上这一轮本来就不打算走本地。
        if (args.model or "").startswith("deepseek/"):
            if not check_ollama(strict=False):
                print("   （本次用的是云端模型，本地不可用只影响「回落兜底」）")
        else:
            check_ollama()

    def dispatch(text: str, *, document: bool = False) -> None:
        forced = None if args.mode == "auto" else args.mode
        m, d = _pick_mode(text, retrievers, forced)
        print(f"🧭 识别为：{m.label}　（{d.reason}）")
        if args.mode == "auto":
            others = " / ".join(x.key for x in modes.all_modes() if x.key != m.key)
            print(f"   如判错，可加 --mode 指定（可选：{others}）")
        run_once(text, retrievers[m.key], model=args.model, mode=m, seed=args.seed,
                 document=document)

    if args.file:
        text, is_doc = _load_file(args.file)
        dispatch(text, document=is_doc)
    elif args.query:
        dispatch(" ".join(args.query))
    else:
        print("\n进入交互模式，输入 q 退出。")
        print("（每个问题都会重新判定民事/刑事）\n")
        lib_mtimes = _lib_mtimes()
        code_stamp = _code_stamp()
        while True:
            try:
                q = input("咨询> ").strip()
            except (EOFError, KeyboardInterrupt):
                print()
                break
            if q.lower() in ("q", "quit", "exit"):
                break
            if q:
                # 改了 mvp/*.py 就必须重启进程才生效（模块已 import 进内存）。
                # 这个不像法条库那样能自动重载，只能提醒。
                now_code = _code_stamp()
                if now_code != code_stamp:
                    print("⚠️  检测到 code 已更新（mvp/*.py 变了），"
                          "但当前会话用的是旧代码。")
                    print("   请退出（q）后重新启动，否则新功能不会生效。\n")
                    code_stamp = now_code

                # 边聊边改法条库时自动重载。
                # Retriever 在启动时把条文和 BM25 索引读进内存，之后不再看文件；
                # 若不检查，用户在另一个窗口加了条文、回来提问却毫无变化，
                # 只会以为"加了没用" —— 这个坑踩过，所以在这里兜住。
                now = _lib_mtimes()
                if now != lib_mtimes:
                    lib_mtimes = now
                    before = {k: len(r.norms) for k, r in retrievers.items()}
                    retrievers = _build_retrievers()
                    after = {k: len(r.norms) for k, r in retrievers.items()}
                    print("🔄 检测到法条库变更，已重新加载："
                          + "；".join(f"{modes.get(k).label} {before.get(k, '?')}"
                                     f" → {after[k]} 条" for k in after) + "\n")
                dispatch(q)


if __name__ == "__main__":
    main()
