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
    """决定这次走民事还是刑事。

    forced 非空时不猜，直接用用户指定的模式（但照样打印一行说明）。
    """
    if forced and forced != "auto":
        m = modes.get(forced)
        return m, mode_detect.Decision(m.key, 0, f"由 --mode {forced} 指定")

    d = mode_detect.detect(query)
    # 第二意见：判定的那边检索不出来、另一边出得来，就改判。
    # 关键词是字面匹配，「商标被抢注」这类会失手；检索闸门更接近事实。
    try:
        civil_ok = bool(retrievers["civil"].search(query))
    except KeyError:
        civil_ok = False
    try:
        criminal_ok = bool(retrievers["criminal"].search(query))
    except KeyError:
        criminal_ok = False
    d = mode_detect.refine_by_retrieval(d, civil_ok=civil_ok, criminal_ok=criminal_ok)

    if d.mode not in retrievers:      # 该模式的库没加载成功
        d = mode_detect.Decision("civil", d.score, d.reason + "（刑事库不可用，回落民事）")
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
) -> None:
    label = getattr(mode, "label", "民事")
    print(f"\n⏳ 正在分析（{label}模式，模型 {model or config.MODEL}）…\n")
    t0 = time.perf_counter()
    try:
        res = A.analyse(query, retriever, model=model, mode=mode, seed=seed)
    except Exception as e:  # noqa: BLE001 —— CLI 层兜底，不让栈信息糊屏
        print(f"❌ 分析失败：{e}")
        return

    print(res.markdown)
    print(f"\n[总耗时 {time.perf_counter() - t0:.1f}s]　校验：{res.verdict.summary}")

    path = A.save(res, query, mode=mode)
    print(f"[报告已保存] {path}")


def run_search(query: str, retriever: Retriever, mode=None) -> None:
    """离线自检：只跑检索，不碰模型。

    这是扩库时的主力工具 —— 秒回、免费，一眼看出某个领域现在能不能召回。
    因此显示**原始分数**并标出是否过门槛，而不是只列过筛的结果：
    被拒时你需要看到"差多少"，才知道是调库还是调阈值。
    """
    scored = retriever.search_scored(query)
    thr = retriever.tuning.min_relevance
    passed = [x for x in scored if x[1] >= thr]
    label = getattr(mode, "label", "民事")

    print(f"\n查询：{query}")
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
    ap.add_argument("-Mode", "--mode", dest="mode", default="auto",
                    choices=["auto", "civil", "criminal"],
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
        # 只跑检索时，同样先判定模式，否则搜的可能是错的那个库
        forced = None if args.mode == "auto" else args.mode
        m, d = _pick_mode(args.search, retrievers, forced)
        print(f"🧭 识别为：{m.label}　（{d.reason}）")
        run_search(args.search, retrievers[m.key], m)
        return

    if not args.no_ollama_check:
        check_ollama()

    def dispatch(text: str) -> None:
        forced = None if args.mode == "auto" else args.mode
        m, d = _pick_mode(text, retrievers, forced)
        print(f"🧭 识别为：{m.label}　（{d.reason}）")
        if args.mode == "auto":
            print(f"   如判错，可加 --mode {'civil' if m.key == 'criminal' else 'criminal'} 指定")
        run_once(text, retrievers[m.key], model=args.model, mode=m, seed=args.seed)

    if args.file:
        dispatch(open(args.file, encoding="utf-8").read().strip())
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
