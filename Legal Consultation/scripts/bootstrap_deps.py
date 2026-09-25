"""无 pip 依赖安装器。仅用于 pip 的临时目录被环境限制时的兜底。

流程：查询 PyPI JSON API → 解析 requires_dist 依赖（用 packaging 的语义简化版
直接 eval 环境标记）→ 只挑纯 Python wheel → 下载到 artifacts/wheels →
用 zipfile 解压进 .venv/Lib/site-packages。

用法：
    .venv\\Scripts\\python.exe scripts\\bootstrap_deps.py httpx jieba
"""
from __future__ import annotations

import json
import os
import ssl
import sys
import urllib.request
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
WHEELS = ROOT / "artifacts" / "wheels"
SITE = ROOT / ".venv" / "Lib" / "site-packages"

# Windows 控制台默认 GBK，中文输出会变乱码
for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

CTX = ssl.create_default_context()

# 可选加速/附加依赖：装了更好，没有也能跑；避免为了它们把安装拖长
# 注意：sniffio、exceptiongroup、typing_extensions 是 anyio/httpx 的**必需**依赖，
# 绝不能放进这个集合。
OPTIONAL = {"brotli", "brotlicffi", "zstandard", "h2", "socksio",
            "click", "rich", "pygments", "colorama"}

# 极简环境标记求值：够用即可，不做 packaging 的完整实现
def _marker_env() -> dict:
    v = sys.version_info
    return {
        "python_version": f"{v.major}.{v.minor}",
        "python_full_version": f"{v.major}.{v.minor}.{v.micro}",
        "sys_platform": "win32" if os.name == "nt" else sys.platform,
        "platform_system": "Windows" if os.name == "nt" else "Linux",
        "os_name": "nt" if os.name == "nt" else "posix",
        "platform_machine": os.environ.get("PROCESSOR_ARCHITECTURE", "AMD64").lower(),
        "extra": "",
    }


_ENV = _marker_env()


def marker_ok(marker: str) -> bool:
    """把 `python_version >= "3.8" and sys_platform == "win32"` 之类的标记求值。"""
    if not marker:
        return True
    expr = marker
    for key, val in _ENV.items():
        expr = expr.replace(key, repr(val))
    expr = expr.replace(" and ", " and ").replace(" or ", " or ")
    try:
        return bool(eval(expr, {"__builtins__": {}}, {}))  # noqa: S307
    except Exception:
        return True  # 求值不了就当满足，宁多装不少装


def fetch_json(name: str) -> dict:
    url = f"https://pypi.org/pypi/{name}/json"
    with urllib.request.urlopen(url, timeout=40, context=CTX) as r:
        return json.load(r)


def pick_wheel(name: str, meta: dict) -> tuple[dict, list[str]]:
    """优先纯 Python wheel；没有就退回源码包（jieba 就只有 sdist）。"""
    ver = meta["info"]["version"]
    urls = [u for u in meta["releases"][ver] if u["filename"].endswith(".whl")]
    pure = [u for u in urls if u["filename"].endswith("-none-any.whl")]
    if not pure:
        sdists = [u for u in meta["releases"][ver]
                  if u["filename"].endswith((".tar.gz", ".zip"))]
        if not sdists:
            raise RuntimeError(
                f"{name} {ver} 既无纯 Python wheel 也无源码包，请改用 pip"
            )
        print(f"  [note] {name} {ver} 无 wheel，使用源码包 {sdists[0]['filename']}")
        pure = [sdists[0]]
    reqs = list(meta["info"].get("requires_dist") or [])
    return pure[0], reqs


def split_req(req: str) -> tuple[str | None, str]:
    """'httpcore==1.*; python_version >= "3.8"' -> ('httpcore', marker)"""
    parts = req.split(";", 1)
    spec = parts[0].strip()
    marker = parts[1].strip() if len(parts) > 1 else ""
    spec = spec.split("[")[0]          # 去掉 extras
    for sep in ("==", ">=", "<=", "~=", "!=", ">", "<"):
        if sep in spec:
            spec = spec.split(sep)[0]
            break
    name = spec.strip()
    return (name or None), marker


def download(url: str, dest: Path, *, tries: int = 4) -> bool:
    """带重试的下载。网络断流（IncompleteRead）在这里很常见。"""
    if dest.exists() and dest.stat().st_size > 0:
        print(f"  已缓存 {dest.name}")
        return True
    for i in range(1, tries + 1):
        try:
            with urllib.request.urlopen(url, timeout=120, context=CTX) as r:
                data = r.read()
            if len(data) < 100:  # 明显不完整
                raise OSError(f"内容过短：{len(data)} 字节")
            dest.write_bytes(data)
            print(f"  下载 {dest.name}（{len(data) // 1024} KB）")
            return True
        except Exception as e:  # noqa: BLE001
            print(f"  [retry {i}/{tries}] {dest.name}: {type(e).__name__} {str(e)[:80]}")
            if dest.exists():
                try:
                    dest.unlink()
                except OSError:
                    pass
    print(f"  [FAIL] 下载失败：{dest.name}")
    return False


def main(argv: list[str]) -> int:
    packages = argv[1:] or ["httpx", "jieba"]
    WHEELS.mkdir(parents=True, exist_ok=True)
    SITE.mkdir(parents=True, exist_ok=True)

    seen: set[str] = set()
    plan: list[tuple[str, Path]] = []
    queue = list(packages)

    while queue:
        name = queue.pop(0).strip().lower()
        if not name or name in seen:
            continue
        seen.add(name)
        try:
            meta = fetch_json(name)
        except Exception as e:  # noqa: BLE001
            print(f"  [warn] 查不到 {name}：{e}")
            continue
        wheel, reqs = pick_wheel(name, meta)
        dest = WHEELS / wheel["filename"]
        if download(wheel["url"], dest):
            plan.append((name, dest))
        else:
            print(f"  [skip] {name} 下载失败，跳过（若是可选依赖不影响主流程）")
        for req in reqs:
            dep, marker = split_req(req)
            if not dep or dep.lower() in seen:
                continue
            if not marker_ok(marker):
                continue
            if dep.lower() in OPTIONAL:
                print(f"  [skip] {dep} 为可选加速依赖，跳过")
                seen.add(dep.lower())
                continue
            queue.append(dep)

    print(f"\n解压 {len(plan)} 个包到 {SITE} …")
    bad = 0
    import tarfile
    for name, dest in plan:
        try:
            if dest.suffix == ".whl":
                with zipfile.ZipFile(dest) as z:
                    z.extractall(SITE)
            elif dest.name.endswith((".tar.gz", ".tgz")):
                with tarfile.open(dest, "r:gz") as t:
                    members = t.getmembers()
                    # 源码包顶层是 <name>-<ver>/，剥掉一层再落到 site-packages，
                    # 这样 jieba/ 之类的包目录直接可见
                    prefix = members[0].name.split("/")[0] + "/" if members else ""
                    for m in members:
                        if not m.name.startswith(prefix):
                            continue
                        m.name = m.name[len(prefix):]
                        if not m.name:
                            continue
                        t.extract(m, SITE, filter="data")
            else:
                raise RuntimeError(f"不认识的包格式：{dest.name}")
        except Exception as e:  # noqa: BLE001
            print(f"  [FAIL] {name}: {e}")
            bad += 1

    print("\n验证导入：")
    import importlib
    for mod in ("httpx", "jieba"):
        try:
            m = importlib.import_module(mod)
            print(f"  ✅ {mod} {getattr(m, '__version__', '(no __version__)')}")
        except Exception as e:  # noqa: BLE001
            print(f"  ❌ {mod}: {e}")
            bad += 1
    return 1 if bad else 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
