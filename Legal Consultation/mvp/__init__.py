"""法律咨询三段论分析 MVP。

包初始化时做一件事：把 stdout/stderr 切到 UTF-8。

为什么需要：本机是中文 Windows，控制台代码页是 GBK(936)。Python 在输出被
重定向到管道/文件时会用 locale 编码（GBK）写 stdout，而本项目全程用
✅ ❌ ⏳ 📄 ⚠️ 这类字符，于是直接崩：

    UnicodeEncodeError: 'gbk' codec can't encode character '✅'

交互式控制台通常没事（Python 用 WriteConsoleW 走 Unicode API），
但 `python -m tests.test_offline > log.txt`、`| tail`、CI、被父进程捕获输出
都会踩到 —— 而 setup.ps1 正是这么调用自检的，结果明明装好了却报"自检未通过"。

放在包 __init__ 里，是为了让所有入口（mvp.cli / tests.* / 阶段二的 server.py）
一次覆盖，不用每个入口各写一遍。
"""
from __future__ import annotations

import sys


def _force_utf8_stdio() -> None:
    """尽力把标准流改成 UTF-8；失败也不该影响主流程。"""
    for stream in (sys.stdout, sys.stderr):
        if stream is None:  # pythonw，无控制台
            continue
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:  # noqa: BLE001 —— 被替换过的流可能没有 reconfigure
            pass

    # stdin 只在被重定向/管道时才改。
    # 不碰交互式控制台：Python 对控制台用 Unicode API 读写，本来就没问题，
    # 而 reconfigure 反而可能把它弄坏。
    #
    # 但管道场景必须改：stdin 默认按 locale(GBK) 解码，而管道里通常是 UTF-8，
    # 于是问题被解成乱码，检索一条都命中不了，最后报出极具误导性的
    # 「未检索到相关法条，请扩充法条库」—— 真正的原因却是编码。
    try:
        if sys.stdin is not None and not sys.stdin.isatty():
            sys.stdin.reconfigure(encoding="utf-8", errors="replace")
    except Exception:  # noqa: BLE001
        pass


_force_utf8_stdio()
