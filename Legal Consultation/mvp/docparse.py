"""文档解析：把 PDF / Word / 文本文件变成能喂给检索与模型的干净正文。

为什么需要单独一层：
    用户手里是**判决书、合同、案例 PDF**（动辄几千上万字），不是一句话提问。
    直接把这坨文字当 query 会同时砸坏两件事：
      · 检索：BM25 分数里绝大部分词与法条无关，会把真正相关的几个词稀释掉；
      · 模型上下文：NUM_CTX=8192，一篇万字判决塞不进去。
    所以解析这一层要先把文档**洗干净**，下游才谈得上分块检索和上下文预算。

依赖策略（跟项目一贯的取舍走）：
    · .docx  → **标准库** zipfile + xml.etree。docx 本质就是个 zip 包着 XML，
               不需要 python-docx，也就不需要它拖来的 lxml。
    · .txt/.md → 直接读。
    · .pdf   → 需要 **pypdf**（纯 Python，无编译）。它是**可选依赖**：
               没装时给出可操作的安装提示，而不是在 import 时就崩。
               这样 requirements.txt 的核心两个包仍然成立。
    · .doc（97-2003 老二进制格式）→ **不支持**，并明说原因。
               它能做，但要么依赖 Word COM（要求装了 Office），
               要么引入一堆二进制解析库 —— 都不值当。转存成 .docx 即可。

⚠️ 已知的清洗难点（都实测过，见下面各自的注释）：
    1. **水印**：人民法院案例库导出的 PDF，每页正文里混着几十个
       "人民法院案例库"，不去掉会污染检索；
    2. **断行**：PDF 抽出来的文字常在句子中间断行（"12月31\\n日，双方签订"），
       中文没有空格可依，接错了会把词切开。
"""
from __future__ import annotations

import re
import zipfile
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

# 支持的后缀 → 人类可读名称
SUPPORTED = {
    ".pdf": "PDF",
    ".docx": "Word 文档",
    ".txt": "文本",
    ".md": "Markdown",
    ".text": "文本",
}
# 明确不支持、但用户很可能拿来的
KNOWN_UNSUPPORTED = {
    ".doc": "Word 97-2003 老格式（二进制）。请用 Word 另存为 .docx 后再试。",
    ".wps": "WPS 格式。请另存为 .docx 或 .pdf。",
    ".pages": "Apple Pages。请导出为 .pdf 或 .docx。",
    ".rtf": "RTF。请另存为 .docx。",
}

# 句子结束标点：以它结尾的行，通常是真的换段，不该跟下一行接起来
_SENT_END = "。！？；：!?;:）)】』」》”\"'"
# 这几类行是标题/小标题，独立成段，不跟下文接
_HEADING_RE = re.compile(
    r"^(关键词|基本案情|裁判要旨|裁判理由|裁判结果|案件索引|案号|法院|"
    r"一审|二审|再审|原告|被告|第三人|上诉人|被上诉人|申请人|被申请人|"
    r"第[一二三四五六七八九十]+[审审部分节章]|"
    r"[一二三四五六七八九十]+[、.．]|（[一二三四五六七八九十]+）)"
)


@dataclass
class Doc:
    """解析结果。raw 与 text 都留一份 —— 出问题时能对照着看是哪一步弄坏的。"""

    text: str                                   # 清洗后的正文
    raw: str = ""                               # 未清洗的原始抽取结果
    source: str = ""                            # 原文件名
    fmt: str = ""                               # 人类可读格式名
    pages: int | None = None                    # PDF 页数
    dropped_lines: list[str] = field(default_factory=list)  # 被当水印丢掉的行
    warnings: list[str] = field(default_factory=list)

    def stats(self) -> str:
        return (f"{self.fmt}　{len(self.text)} 字"
                + (f"　{self.pages} 页" if self.pages else ""))


class DocError(RuntimeError):
    """解析失败。消息要能直接给用户看 —— 说清楚缺什么、怎么办。"""


# ---------------------------------------------------------------------------
# 各格式的原始抽取
# ---------------------------------------------------------------------------
def _extract_pdf(path: Path) -> tuple[str, int]:
    try:
        import pypdf  # 可选依赖，见模块 docstring
    except ImportError as e:
        raise DocError(
            "读 PDF 需要 pypdf（纯 Python，无编译）。装一下：\n"
            "    .\\.venv\\Scripts\\python.exe -m pip install pypdf\n"
            "或者把文档另存为 .docx / .txt 再试。"
        ) from e

    try:
        reader = pypdf.PdfReader(str(path))
    except Exception as e:  # pypdf 对坏文件抛的异常类型很杂，统一转成 DocError
        raise DocError(f"打不开这个 PDF：{e}") from e

    if getattr(reader, "is_encrypted", False):
        raise DocError("这个 PDF 有密码保护，本系统读不了。请先解除保护再试。")

    pages = len(reader.pages)
    chunks: list[str] = []
    for i, pg in enumerate(reader.pages):
        try:
            chunks.append(pg.extract_text() or "")
        except Exception as e:
            # 单页抽不出来不该让整篇失败 —— 记下来继续
            chunks.append("")
            print(f"[warn] PDF 第 {i + 1} 页文字抽取失败：{e}")
    text = "\n".join(chunks)

    if not text.strip():
        raise DocError(
            "这个 PDF 抽不出文字 —— 多半是**扫描件**（图片）。\n"
            "本系统不做 OCR。请用带文字层的 PDF，或先 OCR 成文本。"
        )
    return text, pages


def _extract_docx(path: Path) -> str:
    """用标准库读 docx。docx = 一个 zip，正文在 word/document.xml。

    只取 <w:t> 里的文字，并按 <w:p>（段落）与 <w:br>（换行）切分 ——
    这两步就够还原可读正文，不必引入 python-docx（及其依赖 lxml）。
    """
    try:
        with zipfile.ZipFile(path) as z:
            names = z.namelist()
            if "word/document.xml" not in names:
                raise DocError(
                    "这个 .docx 里没有 word/document.xml，可能不是标准 Word 文件"
                    "（有些是 .doc 改名的，请另存为 .docx）。"
                )
            # 解压炸弹防护：16MB 的 docx 可能藏一个几百 MB 的 document.xml。
            # 原始文件 api.py 已限 16MB，这里再给解压后的正文一个硬上限。
            _MAX_XML = 64 * 1024 * 1024
            info = z.getinfo("word/document.xml")
            if info.file_size > _MAX_XML:
                raise DocError(
                    "这个 .docx 的正文异常巨大，可能是损坏或恶意文件，已拒绝解析。")
            xml = z.read("word/document.xml").decode("utf-8", errors="replace")
    except zipfile.BadZipFile as e:
        raise DocError(
            "这个文件不是有效的 .docx。"
            "如果你手上是老的 .doc，请用 Word 另存为 .docx 再试。"
        ) from e

    # 段落与换行先换成哨兵，再把标签全剥掉，最后还原
    xml = re.sub(r"<w:br\s*/?>", "\n", xml)
    xml = re.sub(r"</w:p>", "\n", xml)
    # <w:t> 里的才是正文；其余标签整块丢掉（否则样式名之类会混进来）
    parts = re.findall(r"<w:t[^>]*>(.*?)</w:t>", xml, flags=re.S)
    text = "".join(parts)
    text = text.replace("&amp;", "&").replace("&lt;", "<").replace("&gt;", ">")
    text = text.replace("&quot;", '"').replace("&apos;", "'")
    # 段落是"标签顺序"信息，findall 拿不回来，用换行的近似还原：
    # 上面把 </w:p> 换成了 \n，但它落在 <w:t> 之外，所以这里按原本的换行补齐
    if "\n" not in text:
        text = re.sub(r"(?<=[。！？；])", "\n", text)

    if not text.strip():
        raise DocError("这个 .docx 里没抽到文字（可能是空的，或正文都在图片/文本框里）。")
    return text


def _extract_text(path: Path) -> str:
    raw = path.read_bytes()
    for enc in ("utf-8-sig", "utf-8", "gb18030"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    # 都不行就用 utf-8 强行解，至少不丢内容（乱码总比报错强，且会带警告）
    return raw.decode("utf-8", errors="replace")


# ---------------------------------------------------------------------------
# 清洗
# ---------------------------------------------------------------------------
def _repeated_prefix(lines: list[str], *, min_count: int = 3,
                     min_len: int = 5, max_len: int = 24) -> str | None:
    """找出"多行以同一串开头"的最长公共前串；没有就返回 None。

    从 min_len 开始逐字加长，直到没有候选为止 —— 停在最长的那一个，
    这样 "人民法院案例库" 会整串被剥掉，而不是只剥掉 "人民法院案例"。
    """
    bad_tail = tuple(_SENT_END) + ("，", "、", "（", "(")
    best: str | None = None
    for n in range(min_len, max_len + 1):
        counts = Counter(ln[:n] for ln in lines if len(ln) > n)
        cands = [p for p, c in counts.items()
                 if c >= min_count and not p.endswith(bad_tail)]
        if not cands:
            break
        best = max(cands, key=len)
    return best


def _looks_like_header(prefix: str, lines: list[str], *, start_ratio: float = 0.6) -> bool:
    """这个重复前串到底是**页眉**，还是碰巧出现在行首的**正文词**？

    判据是分布：页眉几乎只出现在行首（`人民法院案例库`），
    正文词则在句子中间遍地都是（`融某置业公司`）。

    实测踩过：不加这一步，被告公司名会被当成页眉从全文剥掉 ——
    判决书里当事人名反复出现，且那些行恰好都以它开头。
    剥掉之后正文读起来是"被告　辩称"，当事人没了。
    """
    joined = "\n".join(lines)
    total = joined.count(prefix)
    if total <= 0:
        return False
    at_start = sum(1 for ln in lines if ln.startswith(prefix))
    return at_start >= 3 and at_start >= total * start_ratio


def clean(text: str, *, watermark_min_repeat: int = 4) -> tuple[str, list[str]]:
    """洗掉水印、接回断行。返回 (清洗后文本, 被当成水印丢掉的行)。

    两步的顺序**不能反**：先洗水印，再接断行。
    反过来的话，"人民法院案例库"会和相邻的正文接成一行，
    它就再也不满足"整行重复"的判定条件了 —— 水印反而洗不掉。
    """
    raw_lines = [ln.strip() for ln in text.splitlines()]
    stripped = [ln for ln in raw_lines if ln]

    # ---- 第 1 步 a：整行重复的水印 ----
    # 判据是"整行**完全重复**且次数够多"。不用关键词匹配，
    # 是因为水印长什么样各家不一样（页码、"XX法院案例库"、案号…），
    # 而"正文里不会有整行重复十几次"这件事是普适的。
    counts = Counter(stripped)
    dropped: list[str] = []
    kept: list[str] = []
    for ln in stripped:
        if counts[ln] >= watermark_min_repeat and len(ln) <= 40:
            if ln not in dropped:
                dropped.append(ln)
            continue
        kept.append(ln)

    # ---- 第 1 步 b：把水印**就地**去掉 ----
    # ⚠️ 只做整行去重是不够的。实测人民法院案例库导出的 PDF，
    #    页眉和正文**黏在同一行**：
    #        第 1 页人民法院案例库2025-07-2-091-001陆某、张某千诉…
    #    每页后面跟的正文都不一样，所以整行去重永远抓不到它。
    #    但水印本身是**同一串**，就地替换就能去掉。
    joined = "\n".join(kept)
    for w in dropped:
        joined = joined.replace(w, "")
    # 就地去掉后的空行清理
    kept = [ln.strip() for ln in joined.splitlines() if ln.strip()]

    # ---- 第 1 步 c：行首重复的短串（页眉）----
    # 实测：案例库的页眉有时**从不独占一行**，每页都和不同的正文黏在一起：
    #     第 1 页人民法院案例库2025-…-001陆某诉盐城融某置业公司案
    #     第 2 页人民法院案例库被告辩称：项目已停工
    # 整行去重抓不到（每行都不同），但它们**在行首是同一串**。
    #
    # ⚠️ 判据里那条"结尾不能是标点"是关键防线：中文法律文书的正常段落
    #    开头也很爱重复 ——「本院认为」「被告辩称：」「原告陆某诉称：」。
    #    它们要么不足 5 字，要么以「：，」收尾，都会被这条挡住。
    #    被剥掉的东西会记进 dropped_lines 并打印出来，判错了看得见。
    # 页码**必须先剥**，否则下面的公共前串找不到：
    # 例 "第 1 页人民法院案例库…" / "第 2 页人民法院案例库…" 这两个开头
    # 第 2 个字就分岔了，公共前串只剩 "第 "。剥掉页码后才露出真正的页眉。
    page_re = re.compile(r"^第\s*\d+\s*页(\s*[/／]\s*共\s*\d+\s*页)?\s*$")
    kept = [ln for ln in kept if not page_re.match(ln)]
    kept = [re.sub(r"^第\s*\d+\s*页\s*", "", ln) for ln in kept]
    kept = [ln for ln in kept if ln]

    prefix = _repeated_prefix(kept)
    # ⚠️ 光"多行以它开头"**不够** —— 实测把被告公司名「融某置业公司」也剥掉了：
    #    判决书里当事人名本来就反复出现，而这些行恰好都以它开头。
    #    页眉与正文词的区别在于**分布**：页眉几乎只出现在行首，
    #    正文词（公司名、当事人名）在句子中间到处都是。
    if prefix and _looks_like_header(prefix, kept):
        dropped.append(prefix)
        kept = [ln[len(prefix):].strip() if ln.startswith(prefix) else ln for ln in kept]
        kept = [ln for ln in kept if ln]

    # ---- 第 2 步：接断行 ----
    # 中文没有空格，所以接的时候**不加空格**（加了反而把词切开）。
    # 什么时候开新段：上一行以句末标点结束 / 上一行本身是标题 / 本行是标题。
    #
    # ⚠️ "上一行本身是标题"这条不能漏。少了它，标题会把正文吸过来：
    #    实测得到「裁判理由本案的争议焦点有三：…」——
    #    标题确实开了新段，但下一行又接在标题后面了。
    out: list[str] = []
    buf = ""
    for ln in kept:
        if not buf:
            buf = ln
            continue
        starts_new = bool(_HEADING_RE.match(ln))
        # 判"上一行是不是标题"用**有没有句末标点**，不用长度。
        # 早先用 len<=12，结果「一、关于案涉商品房买卖合同应否解除」这种
        # 较长的小标题仍然把正文吸了过来 —— 而标题的特征本来就是
        # "以标题词开头 + 不收句末标点"，跟长短无关。
        buf_is_heading = bool(_HEADING_RE.match(buf)) and not buf.endswith(tuple(_SENT_END))
        prev_ended = buf.endswith(tuple(_SENT_END))
        if prev_ended or starts_new or buf_is_heading:
            out.append(buf)
            buf = ln
        else:
            buf += ln
    if buf:
        out.append(buf)

    return "\n".join(out).strip(), dropped


# ---------------------------------------------------------------------------
# 入口
# ---------------------------------------------------------------------------
def extract(path: str | Path) -> Doc:
    """解析一个文档。失败一律抛 DocError，消息可直接展示给用户。"""
    p = Path(path)
    if not p.exists():
        raise DocError(f"找不到文件：{p}")
    if not p.is_file():
        raise DocError(f"这不是一个文件：{p}")

    ext = p.suffix.lower()
    if ext in KNOWN_UNSUPPORTED:
        raise DocError(f"暂不支持 {ext}：{KNOWN_UNSUPPORTED[ext]}\n"
                       f"目前支持：{'、'.join(SUPPORTED)}")
    if ext not in SUPPORTED:
        raise DocError(f"不认识的后缀 {ext or '(无)'}。\n"
                       f"目前支持：{'、'.join(SUPPORTED)}")

    doc = Doc(text="", source=p.name, fmt=SUPPORTED[ext])

    if ext == ".pdf":
        raw, pages = _extract_pdf(p)
        doc.pages = pages
    elif ext == ".docx":
        raw = _extract_docx(p)
    else:
        raw = _extract_text(p)

    doc.raw = raw
    doc.text, doc.dropped_lines = clean(raw)

    if doc.dropped_lines:
        doc.warnings.append(
            "疑似水印/页眉，已剔除：" + "、".join(repr(x) for x in doc.dropped_lines[:3])
            + (f"（共 {len(doc.dropped_lines)} 种）" if len(doc.dropped_lines) > 3 else "")
        )
    if len(doc.text) < 20:
        doc.warnings.append("清洗后正文过短，可能解析有问题。")
    return doc


def is_document(path: str | Path) -> bool:
    return Path(path).suffix.lower() in SUPPORTED
