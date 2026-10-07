r"""长文档解析与检索离线自检。不依赖 Ollama，也不依赖外部文件。

跑法：
    .\.venv\Scripts\python.exe -m tests.test_docparse

覆盖三层：
  1. **清洗**（水印、页码、接断行、段落切分）—— 用合成文本，不依赖真实 PDF
  2. **解析器**的边界与报错（缺 pypdf、扫描件、老 .doc、不存在）
  3. **分块检索**（chunk_text 不切句、联合召回、引用归一化）

⚠️ 这一层最容易"看起来没问题"：PDF 抽出来的文字是能读的，
所以人眼一扫就放过去了。但水印和断行会**污染检索**，
而引用全称（《中华人民共和国民法典》第X条）根本命中不了 ——
这些都得靠断言钉住，不能靠肉眼。
"""
from __future__ import annotations

import sys
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from mvp import docparse, modes  # noqa: E402
from mvp.norms import Retriever  # noqa: E402

PASS, FAIL = "✅", "❌"
_failures: list[str] = []


def ck(name: str, cond: bool, extra: str = "") -> None:
    print(f"{PASS if cond else FAIL} {name}" + (f"  {extra}" if extra else ""))
    if not cond:
        _failures.append(name)


# ---------------------------------------------------------------------------
# 1) 清洗
# ---------------------------------------------------------------------------
def test_clean() -> None:
    # --- 水印：整行重复 ---
    raw = "\n".join(["人民法院案例库"] * 6 + [
        "原告陆某诉称：2021年12月22日，陆某与被告签订房屋认购合同。",
        "被告辩称：项目停工，短期内无法交付。",
    ])
    text, dropped = docparse.clean(raw)
    ck("整行重复的水印被剔除", "人民法院案例库" not in text, f"剔除={dropped}")
    ck("正文没有被误删", "陆某与被告签订房屋认购合同" in text)

    # --- 水印：黏在正文行里、从不独占一行 ---
    #    实测案例库的导出件就是这样：每页页眉后面跟的正文都不同，
    #    所以整行去重永远抓不到它 —— 只能靠"多行以同一串开头"来认。
    #    ⚠️ 每行正文必须**各不相同**，否则测的就变成"整行重复"那条规则了。
    raw2 = "\n".join([
        "第 1 页人民法院案例库2025-07-2-091-001陆某、张某千诉盐城融某置业公司案",
        "原告陆某、张某千诉称：2021年12月22日签订房屋认购合同。",
        "第 2 页人民法院案例库被告融某置业公司辩称：案涉项目已停工。",
        "法院查明：双方于同年12月31日签订商品房买卖合同。",
        "第 3 页人民法院案例库本院认为：合同目的已无法实现。",
        "判决结果：解除商品房买卖合同及担保贷款合同。",
        "第 4 页人民法院案例库二审法院驳回上诉，维持原判。",
    ])
    t2, dropped2 = docparse.clean(raw2)
    ck("★ 黏在正文行里的页眉也要去掉", "人民法院案例库" not in t2,
       f"残留={t2.count('人民法院案例库')} 剔除={dropped2}")
    ck("页码「第 N 页」被去掉", "第 1 页" not in t2 and "第 4 页" not in t2)
    ck("正文内容仍然保留", "2021年12月22日签订房屋认购合同" in t2)

    # ⚠️ 反向：正常的重复段落开头**不该**被当成页眉剥掉。
    #    中文法律文书里「本院认为」「被告辩称：」这类开头本来就会反复出现。
    legit = "\n".join([
        "本院认为，出卖人逾期交付房屋的，买受人有权解除合同。",
        "被告辩称：案涉项目已停工，短期内无法交付。",
        "本院认为，合同目的已无法实现，应予解除。",
        "被告辩称：其不应承担逾期交付违约金。",
        "本院认为，买受人的主张于法有据，应予支持。",
    ])
    t6, _ = docparse.clean(legit)
    ck("★ 正常的重复开头（本院认为/被告辩称）不被误剥",
       t6.count("本院认为") >= 2 and t6.count("被告辩称") >= 2, repr(t6[:60]))

    # --- ⚠️ 反向：正文词**不能**被当成页眉剥掉 ---
    #    实测踩过：判决书里被告公司名反复出现，且那些行恰好都以它开头，
    #    于是被"多行以同一串开头"这条规则整篇剥掉，正文变成"被告　辩称"。
    #    区别在**分布**：页眉几乎只在行首，正文词在句子中间遍地都是。
    raw3 = "\n".join([
        "人民法院案例库案号2025-07-2-091-001",
        "融某置业公司与陆某签订房屋认购合同。",
        "融某置业公司应当在2023年12月30日前交付房屋。",
        "融某置业公司辩称案涉项目已停工。",
        "融某置业公司未按约定交付房屋。",
        "人民法院案例库二审法院驳回上诉。",
        "人民法院案例库维持原判。",
    ])
    t7, dropped7 = docparse.clean(raw3)
    ck("★ 反复出现的公司名不被误当页眉剥掉", t7.count("融某置业公司") >= 4,
       f"残留 {t7.count('融某置业公司')} 次，剔除={dropped7}")
    ck("真水印仍然被剥掉", "人民法院案例库" not in t7)

    # --- 接断行 ---
    t3, _ = docparse.clean("12月31\n日，双方签订合同\n基本案情\n原告称其已付款。")
    ck("★ 句子中间的断行被接回", "12月31日，双方签订合同" in t3, repr(t3))
    ck("标题独立成段", "\n基本案情\n" in "\n" + t3 + "\n", repr(t3))

    # --- 标题不吞正文（实测坏过：得到「裁判理由本案的争议焦点有三」）---
    t4, _ = docparse.clean("裁判理由\n本案的争议焦点有三：一是合同应否解除。")
    ck("★ 标题不与正文粘连", "裁判理由本案" not in t4, repr(t4))
    lines4 = t4.splitlines()
    ck("标题单独成行", len(lines4) >= 2 and lines4[0] == "裁判理由", repr(lines4))

    # --- 较长的小标题（用长度判据会漏，改用"不收句末标点"）---
    t5, _ = docparse.clean("一、关于案涉商品房买卖合同应否解除\n《民法典》第五百六十三条规定。")
    ck("较长的小标题也不吞正文", "解除《民法典》" not in t5, repr(t5))


# ---------------------------------------------------------------------------
# 2) 解析器边界
# ---------------------------------------------------------------------------
def test_extract(tmp: Path) -> None:
    # 纯文本
    p = tmp / "case.txt"
    p.write_text("原告甲与被告乙签订合同。", encoding="utf-8")
    d = docparse.extract(p)
    ck("txt 能读", "原告甲与被告乙" in d.text, d.stats())
    ck("txt 不算长文档", len(d.text) < 1000)

    # docx（用标准库现场造一个）
    dx = tmp / "case.docx"
    with zipfile.ZipFile(dx, "w") as z:
        z.writestr("word/document.xml",
                   '<?xml version="1.0"?><w:document xmlns:w="x"><w:body>'
                   "<w:p><w:r><w:t>原告甲</w:t></w:r><w:r><w:t>诉被告乙</w:t></w:r></w:p>"
                   "<w:p><w:r><w:t>请求解除合同。</w:t></w:r></w:p>"
                   "</w:body></w:document>")
    d2 = docparse.extract(dx)
    ck("★ docx 用标准库解析成功（不依赖 python-docx）",
       "原告甲" in d2.text and "诉被告乙" in d2.text and "请求解除合同" in d2.text,
       repr(d2.text))
    ck("docx 不产生额外依赖", docparse._extract_docx.__module__ == "mvp.docparse")

    # 报错路径
    for bad_ext, why in ((".doc", "老格式"), (".rtf", "RTF")):
        f = tmp / f"x{bad_ext}"
        f.write_text("x", encoding="utf-8")
        try:
            docparse.extract(f)
            ck(f"{bad_ext} 应报错", False)
        except docparse.DocError as e:
            ck(f"{bad_ext}（{why}）给出可操作提示", "另存为" in str(e), str(e)[:40])

    try:
        docparse.extract(tmp / "不存在.pdf")
        ck("文件不存在应报错", False)
    except docparse.DocError as e:
        ck("文件不存在给出清晰提示", "找不到文件" in str(e))

    xyz = tmp / "case.xyz"
    xyz.write_text("x", encoding="utf-8")      # ⚠️ 必须先建文件，
    try:                                        #    否则报的是"找不到文件"
        docparse.extract(xyz)
        ck("未知后缀应报错", False)
    except docparse.DocError as e:
        ck("未知后缀列出支持格式", "目前支持" in str(e))


# ---------------------------------------------------------------------------
# 3) 分块检索
# ---------------------------------------------------------------------------
def test_chunk_and_search(r: Retriever) -> None:
    # ⚠️ 用换行分段 —— docparse.clean() 的产物就是"一行一段"。
    #    写成单个长行会被当成一个超长段落硬切，那是另一条分支，测不到分块逻辑。
    long_text = "\n".join(f"这是第{i}段案情描述，涉及合同履行与违约责任。" for i in range(60))
    chunks = r.chunk_text(long_text, size=200)
    ck("长文被切成多块", len(chunks) > 5, f"{len(chunks)} 块")
    ck("每块都不超过上限的 2 倍", all(len(c) <= 400 for c in chunks),
       f"max={max(len(c) for c in chunks)}")
    ck("★ 切块不切断句子（每块都以句末标点结尾）",
       all(c.endswith(("。", "！", "？", "；")) for c in chunks),
       repr([c[-3:] for c in chunks[:3]]))

    # 联合召回：一篇判决里混着无关段落，分块后仍应召回到真正相关的那段
    # --- 真正在起作用的机制：文档里**显式引用**的条文会被召回 ---
    # 判决书的「关联索引」段会列出裁判依据，精确命中是最可靠的一路召回
    #（实测那份烂尾楼判决就是靠它把民法典 563/565 顶到最前的）。
    doc = "\n".join([
        "本院认为，出卖人逾期交付房屋且项目已停工，合同目的无法实现。",
        "买受人有权解除商品房买卖合同，并请求返还已付购房款。",
    ] + [f"填充段落第{i}段，内容与本案无关。" for i in range(30)]
      + ["关联索引：《中华人民共和国民法典》第563条、第565条、第566条。"])
    hits = r.search_document(doc)
    ids = [n.id for n in hits]
    ck("长文档检索有结果", bool(hits), f"{len(hits)} 条")
    ck("★ 文档显式引用的条文被召回（判决书「关联索引」走的就是这条路）",
       {"civil_563", "civil_565"} <= set(ids), f"{ids[:6]}")

    # --- 2026-10-07：BM25 重复词累加**已修**（原「⚠️ 已知问题」段）---
    # 旧行为：BM25._score 是 `for w in q:`，遍历**含重复的** token 列表，同一个词
    #   出现几次就累加几次已饱和的分。长文档影响致命 —— 重复 40 次的样板文字
    #   能把不相干条文顶到 **209.1** 分（门槛才 27），真正相关的句子被挤掉。
    # 修法见 mvp/norms.py 的 `search_scored` 第 2 步：查询侧按**唯一词**求和
    #   （问句内部去重 → 扩展词各自去重 → 两段拼接，交叉命中仍计两次，
    #   以保住同义词扩展那一路的加权；全量去重会把"能判缓刑吗"改判回民事）。
    # 修后：同一段样板文字 **17.6** 分，跌回门槛之下。
    boiler = "\n".join([f"填充段落第{i}段，内容与本案无关。" for i in range(40)])
    top = r.search_scored_document(boiler, k=1)
    ck("★ 重复样板文字不再顶穿门槛（只有唯一词参与求和）",
       not top or top[0][1] < r.tuning.min_relevance,
       f"纯填充文本最高分 {top[0][1] if top else 0:.1f}（门槛 {r.tuning.min_relevance:g}）")

    # 不变量：同一问句重复一遍，分数必须**逐位不变**（实测连小数点后多位都相等）。
    # 这条比"我写了 dict.fromkeys"硬得多 —— 谁把去重删了它立刻红，不必重标就能发现。
    # 用 `==` 而不是 isclose：两边求和项完全相同且同序，浮点必须完全相等；
    # 这同时是"求和顺序确定、输出可复现"的保护。
    dup = "去年3月我借给朋友10万，说好3个月还，到现在一分没还"
    ck("★ 同一问句重复，检索分数逐位不变",
       [(n.id, s) for n, s in r.search_scored(dup)]
       == [(n.id, s) for n, s in r.search_scored(dup * 2)],
       "重复提问不应得分更高")

    # 引用归一化：全称必须能命中（实测判决书的「关联索引」整段都是全称）
    ms = r.match_citations("《中华人民共和国民法典》第565条")
    ck("★ 全称引用归一成库内简称", ms and ms[0][0] == "民法典", f"{ms}")
    ck("★ 全称引用能查到条文",
       r.by_cite.get(f"{ms[0][0]}|第{ms[0][1]}条") is not None)
    ck("简称引用仍正常", r.match_citations("《民法典》第565条")[0][0] == "民法典")


def main() -> int:
    import tempfile

    print("=" * 64)
    print("长文档解析与检索自检（不依赖 Ollama）")
    print("=" * 64)

    ck("支持的后缀含 pdf/docx/txt/md",
       {".pdf", ".docx", ".txt", ".md"} <= set(docparse.SUPPORTED))

    test_clean()
    with tempfile.TemporaryDirectory() as td:
        test_extract(Path(td))

    r = Retriever(modes.get("civil").norms_file, tuning=modes.get("civil").tuning)
    test_chunk_and_search(r)

    print("-" * 64)
    if _failures:
        print(f"{FAIL} 失败 {len(_failures)} 项：{_failures}")
        return 1
    print(f"{PASS} 全部通过")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
