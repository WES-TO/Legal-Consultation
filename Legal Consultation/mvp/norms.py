"""法条库加载与检索。零第三方依赖（除 jieba 分词），索引可选落盘 pickle。

设计要点（见部署方案 §5.2）：
- 法条原文永远从库里取，绝不交给模型生成；
- 检索 = 条号精确命中（权重极高） + BM25 语义命中；
- 几百到几千条文，纯 Python 毫秒级，不需要 numpy / 向量库。
"""
from __future__ import annotations

import json
import math
import pickle
import re
from collections import Counter
from dataclasses import dataclass, field

import jieba

from . import config
from .modes import CIVIL_TUNING as _DEFAULT_TUNING

# 《民法典》第六百六十七条 / 民法典第667条 / 民间借贷规定第16条
CITE_RE = re.compile(
    r"《?([\u4e00-\u9fa5]{2,20}?)》?\s*第\s*([0-9零一二三四五六七八九十百千两]+)\s*条"
)

# 一次扫描里同时认「《法规名》」与「第X条」，供 match_citations 做**枚举式引用**
# 的归属判定（"第563条、第565条"里第二条前面没有法规名，得沿用上一条）。
_CITE_STREAM_RE = re.compile(
    r"《(?P<law>[^》]{2,40})》"
    r"|第\s*(?P<no>[0-9零一二三四五六七八九十百千两]+)\s*条"
)
# 裸「第X条」离上一个引用超过这个距离，就不认为还是同一个法的连续引用。
# 40 字足够覆盖"、第565条、第566条"这类枚举，又不至于把远处的条号也拉进来。
_CITE_CARRY_DISTANCE = 40

_CN_DIGITS = {
    "零": 0, "一": 1, "二": 2, "两": 2, "三": 3, "四": 4,
    "五": 5, "六": 6, "七": 7, "八": 8, "九": 9,
}


def cn_num_to_int(text: str) -> int | None:
    """把「六百六十七」这类中文条号转成 667。转不动就返回 None。"""
    if text.isdigit():
        return int(text)
    if not text or any(ch not in _CN_DIGITS and ch not in "十百千" for ch in text):
        return None

    total, section, number = 0, 0, 0
    for ch in text:
        if ch in _CN_DIGITS:
            number = _CN_DIGITS[ch]
        elif ch == "十":
            section += (number or 1) * 10
            number = 0
        elif ch == "百":
            section += (number or 1) * 100
            number = 0
        elif ch == "千":
            section += (number or 1) * 1000
            number = 0
    return total + section + number


@dataclass
class Norm:
    id: str
    law: str
    short: str
    no: str
    text: str
    num: int | None = None
    hierarchy: str = "法律"
    status: str = "effective"
    tags: list[str] = field(default_factory=list)
    effective_from: str | None = None
    source: str | None = None
    # 刑法条文自带的罪名（如「交通肇事罪」）；民事条文没有，为 None
    charge: str | None = None
    # 本条的**前提性关联条文**的 id（如交通肇事罪 → 道交法「道路」定义）。
    # 这类条文是定义/前提，天然不会被字面检索命中，只能靠显式声明带出。
    related: list[str] = field(default_factory=list)

    def block(self) -> str:
        """注入提示词的紧凑格式。小模型看到的东西越少越准。"""
        return f"[{self.id}] 《{self.short}》{self.no}：{self.text}"

    def cite(self) -> str:
        return f"《{self.law}》{self.no}"

    @property
    def cite_key(self) -> str:
        """用于条号反查的键：民法典|第六百六十七条"""
        return f"{self.short}|{self.no}"


class BM25:
    """朴素 BM25。纯 Python，几百条法条下延迟 < 5ms。"""

    def __init__(self, docs: list[list[str]], k1: float = 1.5, b: float = 0.75):
        self.k1, self.b = k1, b
        self.N = len(docs)
        self.tf = [Counter(d) for d in docs]
        self.len = [len(d) for d in docs]
        self.avg = (sum(self.len) / self.N) if self.N else 1.0
        df: Counter[str] = Counter()
        for d in docs:
            df.update(set(d))
        self.idf = {
            w: math.log(1 + (self.N - n + 0.5) / (n + 0.5))
            for w, n in df.items()
        }

    def _score(self, q: list[str], i: int) -> float:
        """★ 对 `q` 里**每一个元素**求和，重复元素会被重复累加 —— 这是刻意的。

        标准 BM25 按唯一词求和，所以这个循环看着像个 bug，**但它不是**：
        `q` 的"重复"是 `search_scored` 用来表达权重的手段（同义词扩展词与用户
        原话的交叉命中计两次 = 扩展那一路的加权）。在 `q` 进来之前去重就对了，
        在这里去重等于把扩展路的权重抹平 —— 实测会让"能判缓刑吗"从刑事改判回
        民事（见 `search_scored` 里那段注释）。

        想"顺手修好"这里的话，请先读 `search_scored` 的第 2 步。
        """
        s = 0.0
        tf, length = self.tf[i], self.len[i]
        for w in q:
            f = tf.get(w)
            if not f:
                continue
            denom = f + self.k1 * (1 - self.b + self.b * length / self.avg)
            s += self.idf.get(w, 0.0) * (f * (self.k1 + 1)) / denom
        return s

    def search(self, q: list[str], k: int) -> list[tuple[int, float]]:
        """按分数降序取前 k，返回 **`[(下标, 分数)]`**。**不做任何去重**，理由见 `_score`。

        ⚠️ 别往这里加 `set()` / `dict.fromkeys()`：去重的职责在调用方
        （`search_scored`），它还必须保住扩展词与原话的交叉重复。

        ⚠️ 注意元组顺序：`scored` 里存的是 `(分数, 下标)`（为了直接按 -x[0] 排序），
        所以下面必须写成 `for s, i in`。写成 `for i, s in` 会把这个顺序翻过来 ——
        调用方 `for idx, score in self.bm25.search(...)` 就会拿浮点分数当下标，
        报 `TypeError: list indices must be integers or slices, not float`。
        """
        scored = [(self._score(q, i), i) for i in range(self.N)]
        scored.sort(key=lambda x: (-x[0], x[1]))
        return [(i, s) for s, i in scored[:k] if s > 0]


def tokenize(text: str) -> list[str]:
    """搜索引擎模式切得更细，召回更好，并滤掉虚词与标点。

    为什么要滤虚词（这是实测出来的真问题，不是洁癖）：
    BM25 的 IDF 是在**当前语料**上算的，而法律条文里几乎不出现
    「我 / 了 / 的 / 呢」这类词，于是它们的 IDF 极高。一句口语化的提问
    会因为这些零信息量的词而与某条长条文碰出很高的分数 ——

        查询「同事抢注了我的商标，我该怎么办？」
        得分 10.18 的竟是《民法典》第725条（买卖不破租赁），
        命中的词只有 ['我', '，', '了', '的']

    这种虚词噪声既污染排序，又会顶穿相关性门槛，让库外问题重新被硬答。
    """
    out: list[str] = []
    for w in jieba.cut_for_search(text):
        w = w.strip()
        if not w or w in STOPWORDS:
            continue
        if all(ch in _PUNCT for ch in w):      # 纯标点
            continue
        out.append(w)
    return out


# 中文虚词/功能词 + 标点。命中即丢弃。
STOPWORDS: set[str] = set("""
的 了 我 你 他 她 它 我们 你们 他们 咱们 自己 大家
是 在 有 和 与 及 或 也 都 就 还 又 再 却 而 而且 但 但是 不过
不 没 没有 无 未 很 太 更 最 挺 比 较
这 那 这个 那个 这些 那些 这样 那样 这里 那里
一个 一些 什么 怎么 怎么办 为什么 哪 哪些 哪个 如何 多少
可以 应该 应当 需要 能够 会 能 要 想 让 被 把 给 对 向 从 到 于 为 以
个 件 些 点 种 次 位 名 条 款 项 等 等等
吗 呢 吧 啊 呀 哦 嗯 的话 来说 而言 关于 对于 根据 按照 以及 并且 或者 如果 因为 所以
先生 女士 老师 朋友 同事 对方 他 他们
""".split())

# 中英文标点
_PUNCT = set("，。、；：？！“”‘’（）《》〈〉【】—…·,.;:?!\"'()[]{}<>-—/\\|~`@#$%^&*+=_"
             " \t\n\r　")


def init_jieba_cache() -> str:
    """把 jieba 词典缓存放进工作区，别写系统临时目录。

    受限/沙箱环境下系统临时目录可能不可写，jieba 首次加载会直接崩。
    """
    try:
        cache_dir = config.ARTIFACTS / "jieba"
        cache_dir.mkdir(parents=True, exist_ok=True)
        jieba.dt.cache_file = str(cache_dir / "jieba.cache")
        jieba.dt.tmp_dir = str(cache_dir)
        return str(cache_dir)
    except Exception:  # noqa: BLE001 —— 缓存位置失败不该阻塞主流程
        return ""


def load_norms(path=None) -> list[Norm]:
    """读取 JSONL 法条库。空行跳过，未知字段忽略。"""
    path = path or config.NORMS_FILE
    norms: list[Norm] = []
    with open(path, "r", encoding="utf-8") as f:
        for lineno, line in enumerate(f, 1):
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            try:
                d = json.loads(line)
            except json.JSONDecodeError as e:
                raise ValueError(f"{path}:{lineno} 不是合法 JSON：{e}") from e
            norms.append(Norm(
                id=d["id"],
                law=d["law"],
                short=d.get("short") or d["law"],
                no=d["no"],
                text=d["text"],
                num=d.get("num"),
                hierarchy=d.get("hierarchy", "法律"),
                status=d.get("status", "effective"),
                tags=d.get("tags") or [],
                effective_from=d.get("effective_from"),
                source=d.get("source"),
                charge=d.get("charge"),
                related=d.get("related") or [],
            ))
    return norms


class Retriever:
    """法条检索器。构造一次，全局复用。

    `tuning` 为空时回落到 config 里既有的民事调参，
    因此既有的民事调用点（`Retriever()`）行为完全不变。
    """

    def __init__(self, path=None, *, tuning=None, use_cache: bool = False) -> None:
        self.tuning = tuning or _DEFAULT_TUNING
        self.norms: list[Norm] = load_norms(path)
        if not self.norms:
            raise RuntimeError(
                f"法条库为空或不存在：{path or config.NORMS_FILE}\n"
                "请检查 data/norms/*.jsonl。"
            )
        self.by_id: dict[str, Norm] = {}
        self.by_cite: dict[str, str] = {}
        self._index: dict[str, int] = {}
        # 最近一次检索的最高分，用于诊断"为什么被拒"
        self.last_top_score: float = 0.0
        for i, n in enumerate(self.norms):
            if n.id in self.by_id:
                raise RuntimeError(f"法条库存在重复 id：{n.id}")
            self.by_id[n.id] = n
            self._index[n.id] = i
            for key in (n.cite_key, f"{n.short}|第{n.num}条" if n.num else None):
                if key:
                    self.by_cite.setdefault(key, n.id)
        # 库内全部简称，按长度倒序 —— `_to_short` 要靠它把全称归一。
        # 倒序是为了让更具体的简称先命中（否则短简称会抢走长简称的匹配）。
        self._shorts = sorted({n.short for n in self.norms}, key=len, reverse=True)
        init_jieba_cache()
        self.bm25 = BM25([tokenize(f"{n.text} {' '.join(n.tags)}") for n in self.norms])
        # 向量路（BM25 之外的第二路召回）。**懒加载**：不打开开关就完全不碰，
        # 失败也一律静默退回纯 BM25 —— 向量是增强，不是依赖。见 mvp/embed.py。
        self.vec = None
        self._vec_tried = False
        if use_cache:
            self.save_index()

    # ---------------- 检索 ----------------
    def expand(self, query: str) -> list[str]:
        """把口语化说法扩展成法条用语，弥补纯 BM25 的召回短板。"""
        extra: list[str] = []
        for triggers, targets in self.tuning.synonyms.items():
            if any(t in query for t in triggers):
                extra.extend(targets)
        return extra

    def search(self, query: str, k: int | None = None) -> list[Norm]:
        """带相关性门槛的检索。分数低于阈值的整批丢弃。

        丢弃而不是"矮子里拔将军"，是因为库里没有的领域照样能匹配到几个
        字面上的高频词，分数虽然低，但一旦喂给模型，弱模型会把它编织成
        一份看起来专业的错误意见 —— 对法律工具来说这是最坏的失败模式。
        """
        ranked = self.search_scored(query, k=k)
        self.last_top_score = ranked[0][1] if ranked else 0.0
        hits = [n for n, s in ranked if s >= self.tuning.min_relevance]
        kk = k or self.tuning.top_k
        vec = self._ensure_vec()
        if vec is not None and hits:
            hits = self._fuse(query, hits, vec, kk)
        return self._with_related(hits)

    # ------------------------------------------------------------------
    # 长文档（判决书/合同）专用：分块检索后联合召回
    # ------------------------------------------------------------------
    def chunk_text(self, text: str, *, size: int = 400, max_chunks: int = 40) -> list[str]:
        """按段落累积切块。**不切句子** —— 切开的地方词就废了。

        段落来自 `docparse.clean()`，已经是"一句一段"或"一自然段一行"。
        段落本身超长（少见）时才按标点硬切。
        """
        chunks: list[str] = []
        buf = ""
        for para in (text or "").splitlines():
            para = para.strip()
            if not para:
                continue
            if len(buf) + len(para) <= size:
                buf += para
                continue
            if buf:
                chunks.append(buf)
            # 单段就超长：按句末标点切开，避免一整段被截断丢掉
            while len(para) > size * 2:
                cut = max(para.rfind(p, 0, size * 2) for p in "。！？；")
                cut = cut + 1 if cut > 0 else size * 2
                chunks.append(para[:cut])
                para = para[cut:]
            buf = para
            if len(chunks) >= max_chunks:
                break
        if buf and len(chunks) < max_chunks:
            chunks.append(buf)
        return chunks

    def search_scored_document(
        self, text: str, *, k: int | None = None,
        chunk_size: int = 400, max_chunks: int = 40,
    ) -> list[tuple[Norm, float]]:
        """分块联合召回的**未过滤**版本（不过门槛），供探针与诊断用。

        与 `search_scored` 对应 —— 那个是"一句话提问"的原始打分，
        这个是"一篇文档"的原始打分。`-Search` 两种都要能跑，
        否则扩库时没法量文档类输入的效果。
        """
        kk = k or self.tuning.top_k
        best: dict[str, float] = {}
        for ch in self.chunk_text(text, size=chunk_size, max_chunks=max_chunks):
            for n, s in self.search_scored(ch, k=max(kk * 2, 12)):
                if s > best.get(n.id, float("-inf")):
                    best[n.id] = s
        ordered = sorted(best.items(), key=lambda kv: (-kv[1], kv[0]))
        return [(self.by_id[nid], s) for nid, s in ordered[:kk]]

    def search_document(
        self, text: str, *, k: int | None = None,
        chunk_size: int = 400, max_chunks: int = 40,
    ) -> list[Norm]:
        """长文档检索：**分块后联合召回**（每条取各块中的最高分）。

        为什么不直接把整篇当 query 喂进去：
            BM25 的分数是全体词的贡献之和。一篇 4000 字的判决里，
            与法条无关的词占绝大多数 —— 「某小区」「原告」「2022年」
            这些会把「解除」「返还」「贷款」这几个真正相关的词的贡献
            稀释掉。实测整篇做 query 的**最高分反而不如其中一段**。
            切块后每块各自打分再取最大值，等于让每个"争点段落"
            都有机会单独说话。

        与 `search()` 的关系：同样是"高于门槛才返回"，门槛也没变 ——
        变的只是**打分方式**（分块取最大，而不是整篇求和）。
        """
        ranked = self.search_scored_document(
            text, k=k, chunk_size=chunk_size, max_chunks=max_chunks)
        self.last_top_score = ranked[0][1] if ranked else 0.0
        hits = [n for n, s in ranked if s >= self.tuning.min_relevance]
        return self._with_related(hits)

    def document_top_score(self, text: str, *, chunk_size: int = 400,
                           max_chunks: int = 40) -> float:
        """只算分不返回条文 —— 探针与门槛判定要用。**不触发向量路。**"""
        best = 0.0
        for ch in self.chunk_text(text, size=chunk_size, max_chunks=max_chunks):
            sc = self.search_scored(ch, k=1)
            if sc and sc[0][1] > best:
                best = sc[0][1]
        return best

    # 向量路：懒加载 + 融合。见 mvp/embed.py 的模块说明。
    def _ensure_vec(self):
        """懒加载向量索引。**任何失败都静默退回纯 BM25**，不抛异常。

        向量是"锦上添花"，不是"没它不行"：模型没拉、索引建不出来、
        Ollama 没起 —— 都不该让整个检索挂掉。
        """
        if self._vec_tried:
            return self.vec
        self._vec_tried = True
        if not config.EMBED_ENABLED:
            return None
        try:
            from . import embed
            if not embed.available():
                return None
            self.vec = embed.VectorIndex.load_or_build(
                [f"{n.cite()}：{n.text}" for n in self.norms], verbose=False)
        except Exception:  # noqa: BLE001
            self.vec = None
        return self.vec

    def _fuse(self, query: str, bm25_hits: list[Norm],
              vec, k: int) -> list[Norm]:
        """融合 = **BM25 打底 + 向量补充**。BM25 的顺序一个字节都不动。

        为什么不直接 RRF 全融合（试过，退回来了）：RRF 会打乱 BM25 已经排好的
        序列。实测（民事 50 条端到端，TOP_K=16 + RRF）注入命中确实从 9/20 升到
        12/20，但端到端只从「对 17 / 错 0」变成「对 18 / 错 2」—— n11 赠与案和
        n12 未成年人充值**答反**，因为模型从被打乱的新清单里挑错了条文。

        **BM25 在它擅长的那些案子上是准的，不该动它的顺序。**

        两路的互补关系是实测出来的（20 条已人工认定正确条文的案例）：

            n04 网购手机运输损毁 → BM25 第 5  / 向量第 17   （BM25 胜）
            n19 无偿保管         → BM25 第 19 / 向量第 1    （向量胜）
            n32 护肤品过敏       → BM25 第 42 / 向量第 2    （向量胜）

        所以：交集的顺序听 BM25，BM25 漏掉的由向量补，且**限量**——
        补太多会稀释提示词（实测注入 16 条比 8 条慢 38%，且模型方差变大）。
        """
        have = {n.id for n in bm25_hits}
        out = list(bm25_hits)
        added = 0
        for i, cos in vec.search(query, k=max(k * 3, 24)):
            if added >= config.EMBED_SUPPLEMENT:
                break
            if cos < config.EMBED_MIN_COS:
                break                    # 余弦降序，后面的更低，不用再看
            n = self.norms[i]
            if n.id in have:
                continue
            have.add(n.id)
            out.append(n)
            added += 1
        return out

    def _with_related(self, hits: list[Norm]) -> list[Norm]:
        """把命中条文声明的关联条文一并带出。

        为什么不能靠检索：有些条文是**前提性定义**，天然不会被字面命中。
        《道路交通安全法》第一百一十九条定义「道路」，而交通肇事罪以
        「事发地属于道路」为前提 —— 用户不提「道路」时（也就是最需要这条
        定义的时候），BM25 给它 0 分。实测：
            车库撞人（问题里没有「道路」二字） → 0 分
            明问「地下车库算不算道路」        → 16.8 分，仍低于门槛 20
        降门槛不行（门槛是刻意标定的），所以只能让条文之间显式声明依赖。
        """
        seen = {n.id for n in hits}
        out = list(hits)
        for n in hits:
            for rid in getattr(n, "related", None) or []:
                if rid in seen:
                    continue
                i = self._index.get(rid)
                if i is None:
                    continue          # 声明的关联条不在库里，静默跳过
                seen.add(rid)
                out.append(self.norms[i])
        return out

    def search_scored(self, query: str, k: int | None = None) -> list[tuple[Norm, float]]:
        """返回 [(Norm, score)]，不做相关性过滤。供自检/调参用。"""
        k = k or self.tuning.top_k
        ranks: dict[int, float] = {}

        # 1) 条号精确命中：直接给满分，保证排最前
        for short, no in self.match_citations(query):
            nid = self.by_cite.get(f"{short}|第{no}条")
            if nid:
                ranks[self._index[nid]] = self.tuning.cite_hit_score

        # 2) BM25 语义命中（原查询 + 同义词扩展）
        #
        # ★ 查询侧必须按**唯一词**求和（2026-10-07 修）。`BM25._score` 是 `for w in q:`，
        #   遍历的是传进来的整个 token 列表 —— 同一个词出现几次就累加几次，而每一项
        #   都是已饱和的分。实测：40 段重复的样板文字能把无关条文顶到 **209 分**
        #   （门槛才 27），长文档分析里真正相关的句子因此被挤掉。
        #   见 tests/test_docparse.py 的两条断言。
        #
        # ⚠️ 但**不能把整个列表一把去重** —— 同义词扩展的重复是在承重的：
        #     tokenize("能判缓刑吗") = ['能判','缓刑']，expand() 又追加了 '缓刑'，
        #     这个"计两次"让刑事侧拿到 32.46 分；全量去重后掉到 24.00，跌破刑事门槛，
        #     mode_detect.refine_by_retrieval 会把这句话**从刑事改判回民事**
        #     （tests/test_criminal.py 守着这条路由）。
        #     那正是"扩展词"相对"用户原话"的加权，去掉它等于砍掉一路召回。
        #
        # 所以分三步走：问句内部去重 → 扩展词各自去重 → 两段拼接（交叉命中仍计两次）。
        # dict.fromkeys 保序，求和顺序确定，输出仍然可复现。
        #
        # 【将来】正解是把扩展做成独立的带权一路：score = bm25(unique_q) + w * bm25(unique_ex)，
        #   而不是靠"塞重复 token"来加权。本轮只做去重，不动加权结构。
        q = list(dict.fromkeys(tokenize(query)))
        ex: list[str] = []
        for extra in self.expand(query):
            ex.extend(tokenize(extra))
        ex = list(dict.fromkeys(ex))
        for idx, score in self.bm25.search(q + ex, k=k * 3):
            ranks[idx] = ranks.get(idx, 0.0) + score

        # 3) 时效信号加权：用户问"过了多久/还能不能告"时，
        #    把诉讼时效相关条文顶上来，否则会被借款合同类高频词挤掉
        if any(sig in query for sig in self.tuning.time_signals):
            for i, n in enumerate(self.norms):
                if any(t in n.tags for t in self.tuning.time_boost_tags):
                    ranks[i] = ranks.get(i, 0.0) + self.tuning.time_boost

        # 4) 高频核心条文加权：抵消 BM25 对短条文的长度惩罚。
        #    民事侧第 2 组（举证责任条文）只给一半，避免把"小前提"抬到超过"大前提"；
        #    哪些组减半由 `half_boost_rule_indices` 显式声明 —— 早先按位置写死
        #    `rule_i == 1`，把刑事侧的人身类规则也一起减半了（见该字段的注释）。
        half = self.tuning.half_boost_rule_indices
        for rule_i, (triggers, ids) in enumerate(self.tuning.priority_rules):
            if not any(t in query for t in triggers):
                continue
            boost = self.tuning.priority_boost
            if rule_i in half:
                boost *= self.tuning.evidence_boost_ratio
            for nid in ids:
                i = self._index.get(nid)
                if i is not None:
                    ranks[i] = ranks.get(i, 0.0) + boost

        ordered = sorted(ranks.items(), key=lambda x: (-x[1], x[0]))
        return [(self.norms[i], s) for i, s in ordered[:k]]

    def _to_short(self, name: str) -> str:
        """把法规名归一到库里的简称。

        ⚠️ 不做这一步，**全称引用完全命中不了**：`match_citations` 从
        「《中华人民共和国民法典》第565条」里抽出来的是全称，而 `by_cite`
        的键是简称（`民法典|第565条`），查表直接 None。

        实测（2026-09-25，一份判决书）：**「关联索引」整段都是全称写法**，
        于是那份判决自己列出的最关键几条（民法典 565/566/577/585）
        **一条都没被引用命中** —— 而它们恰恰是本案的裁判依据。
        短查询平时很少写全称，所以这个洞一直没露出来；
        长文档一来就暴露了。

        归一规则：优先整串命中；否则取**包含在名字里最长的**简称
        （取最长是为了让「民间借贷规定」不会被更短的库内简称抢走）。
        """
        if not name:
            return name
        if f"{name}|第1条" in self.by_cite:
            return name
        for s in self._shorts:
            if s in name:
                return s
        return name

    def match_citations(self, text: str) -> list[tuple[str, str]]:
        """抽出文本里出现的《法规》第X条，返回 [([库里简称], 条号原文)]。

        返回的法规名已经**归一成库里的简称**，调用方可以直接拿去查 by_cite。

        ⚠️ 必须支持**枚举式引用**："《中华人民共和国民法典》第563条、第565条、第566条"。
        原实现只用 CITE_RE 扫一遍，而那条正则要求「第X条」前面有 2~20 个法规名字符 ——
        枚举里第二条往后前面只有"、"，于是**整串只认得出第一条**。
        实测判决书的「关联索引」正是这个格式：一份判决列出四条依据，
        只能命中一条，剩下三条白写。**这是长文档模式下最起作用的一路召回**。

        向后携带法规名时加了**距离上限**：裸「第X条」只有在离上一个引用足够近
        （枚举列表/连续引用）时才归给同一个法；离得远的裸条号不认，
        免得把文档里别的法规的条号也一股脑算到《民法典》头上。
        """
        out: list[tuple[str, str]] = []
        current: str | None = None
        last_end = -1
        # 一次扫描里同时认「《法规名》」和「第X条」，靠顺序决定归属
        for m in _CITE_STREAM_RE.finditer(text):
            if m.group("law"):
                current = self._to_short(m.group("law"))
                last_end = m.end()
                continue
            no = m.group("no")
            if current is None:
                continue
            if last_end >= 0 and m.start() - last_end > _CITE_CARRY_DISTANCE:
                continue          # 离得太远，不认为是同一个法的连续引用
            out.append((current, no))
            # 中文条号追加一个阿拉伯等效形式，便于与库里 num 字段对上
            num = cn_num_to_int(no)
            if num is not None and not no.isdigit():
                out.append((current, str(num)))
            last_end = m.end()
        return out

    # ---------------- 取用 ----------------
    def get(self, norm_id: str) -> Norm | None:
        return self.by_id.get(norm_id)

    def exists(self, norm_id: str) -> bool:
        return norm_id in self.by_id

    def block(self, norms: list[Norm]) -> str:
        return "\n".join(n.block() for n in norms)

    # ---------------- 索引缓存 ----------------
    def save_index(self, path=None) -> None:
        path = path or (config.ARTIFACTS / "bm25.pkl")
        with open(path, "wb") as f:
            pickle.dump(
                {"ids": [n.id for n in self.norms], "bm25": self.bm25},
                f,
                protocol=pickle.HIGHEST_PROTOCOL,
            )
