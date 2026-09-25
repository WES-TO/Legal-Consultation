"""向量检索：BM25 之外的第二路召回。

为什么要这一路 —— BM25 只看**字面**，而 50 条新题实测下来，失败的大头恰恰是
"字面完全不重合"。这一类加多少同义词都补不完（真实用户的说法是无穷的）：

  · n39 健身房预付卡退款：案情说「年卡」「退还剩余费用」，
    消保法第 53 条说「**预收款**」「**退回预付款**」——条文在库里，
    BM25 只给 12.7 分（门槛 27），排第 4 却过不了门槛；
  · n44 账号被盗用冒名借钱：该用民法典 171 条（无权代理），BM25 排**第 228 名**；
  · k89 拦路逼交现金：该用抢劫罪（crim_263），BM25 **零召回**（分数 0）；
  · k53 超市藏匿手机：该用盗窃罪（crim_264），同样零召回。

换句话说：这不是"词表不全"，是"匹配方式不对"。补词条是打补丁，换一路匹配是换机制。

设计约束（照抄项目既有风格，见 requirements.txt 的注释）：
  · **纯 Python，不引 numpy / torch**。库里 1200+ 条，向量先归一化成单位向量，
    检索退化成点积，纯 Python 够快（实测量级：1200 × 1024 维 ≈ 0.1~0.3 秒）。
  · 走 **Ollama HTTP API**，与 mvp/llm.py 同一套客户端设置（trust_env=False，
    本机代理会把 127.0.0.1:11434 也塞进代理，吃 502）。
  · 索引**落盘缓存**到 artifacts/ —— 1200 条只算一次 embedding。
    缓存带模型名 + 库指纹，换模型或改库会自动重建，**不会拿旧向量配新库**。
  · **不替代 BM25，是并联的第二路**：BM25 擅长条号/术语的精确命中，
    向量擅长"换了说法还认得出"。两路融合（见 fuse.py）。
"""
from __future__ import annotations

import hashlib
import json
from array import array
from pathlib import Path

import httpx

from . import config

EMBED_DIR = config.ARTIFACTS / "embed"
_BATCH = 64


def _client(timeout: float = 300.0) -> httpx.Client:
    """同 mvp/llm.py：Ollama 永远在本机，不走任何代理。"""
    return httpx.Client(timeout=timeout, trust_env=False)


def embed(texts: list[str], *, model: str | None = None,
          timeout: float = 300.0) -> list[list[float]]:
    """批量取向量。分批调用，避免一次塞太多。"""
    model = model or config.EMBED_MODEL
    out: list[list[float]] = []
    with _client(timeout) as c:
        for i in range(0, len(texts), _BATCH):
            chunk = texts[i:i + _BATCH]
            r = c.post(f"{config.OLLAMA_HOST}/api/embed",
                       json={"model": model, "input": chunk})
            r.raise_for_status()
            out.extend(r.json()["embeddings"])
    return out


def _unit(v: list[float]) -> list[float]:
    """归一化成单位向量：检索时点积即余弦。"""
    n = sum(x * x for x in v) ** 0.5
    return [x / n for x in v] if n else v


def library_fingerprint(texts: list[str]) -> str:
    """库指纹：只要条文内容或顺序变了，指纹就变，缓存自动失效。"""
    h = hashlib.sha256()
    for t in texts:
        h.update(t.encode("utf-8"))
        h.update(b"\x00")
    return h.hexdigest()[:16]


class VectorIndex:
    """法条向量索引。构建一次、落盘、后续只查。

    用法：
        idx = VectorIndex.load_or_build(norms_texts)   # 有缓存就不重算
        hits = idx.search("问题原文", k=20)            # [(下标, 余弦)]
    """

    def __init__(self, texts: list[str], vecs: list[list[float]],
                 model: str, fingerprint: str) -> None:
        self.texts = texts
        self.model = model
        self.fingerprint = fingerprint
        self.dim = len(vecs[0]) if vecs else 0
        self._flat = array("f")
        for v in vecs:
            self._flat.extend(v)

    # ---------- 检索 ----------
    def search(self, query: str, k: int = 20) -> list[tuple[int, float]]:
        """返回 [(条文下标, 余弦相似度)]，按相似度降序。"""
        q = _unit(embed([query])[0])
        flat, dim = self._flat, self.dim
        scored = []
        for i in range(len(self.texts)):
            base = i * dim
            s = 0.0
            for j in range(dim):
                s += flat[base + j] * q[j]
            scored.append((s, i))
        scored.sort(key=lambda x: (-x[0], x[1]))
        return [(i, s) for s, i in scored[:k]]

    # ---------- 缓存 ----------
    def _path(self) -> Path:
        return EMBED_DIR / f"{self.model.replace(':', '-').replace('/', '_')}-" \
                           f"{self.fingerprint}.bin"

    def save(self) -> Path:
        EMBED_DIR.mkdir(parents=True, exist_ok=True)
        p = self._path()
        with p.open("wb") as f:
            f.write(f"{self.model}\n{self.dim}\n{len(self.texts)}\n".encode())
            self._flat.tofile(f)
        return p

    @classmethod
    def load_or_build(cls, texts: list[str], *, model: str | None = None,
                      verbose: bool = True) -> "VectorIndex":
        model = model or config.EMBED_MODEL
        fp = library_fingerprint(texts)
        p = EMBED_DIR / f"{model.replace(':', '-').replace('/', '_')}-{fp}.bin"
        if p.exists():
            with p.open("rb") as f:
                m = f.readline().decode().strip()
                dim = int(f.readline())
                n = int(f.readline())
                flat = array("f")
                flat.fromfile(f, dim * n)
            if verbose:
                print(f"向量索引命中缓存：{p.name}（{n} 条 × {dim} 维）")
            idx = cls.__new__(cls)
            idx.texts, idx.model, idx.fingerprint = texts, m, fp
            idx.dim, idx._flat = dim, flat
            return idx

        if verbose:
            print(f"构建向量索引：{len(texts)} 条，模型 {model}（首次较慢，之后走缓存）")
        vecs = [_unit(v) for v in embed(texts, model=model)]
        idx = cls(texts, vecs, model, fp)
        p = idx.save()
        if verbose:
            print(f"已落盘 → {p.name}（{p.stat().st_size / 1e6:.1f} MB）")
        return idx


def available() -> bool:
    """Ollama 里有没有这个 embedding 模型。没有就静默退回纯 BM25。"""
    try:
        from . import llm
        return llm.has_model(config.EMBED_MODEL)
    except Exception:  # noqa: BLE001
        return False
