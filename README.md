# 法律咨询系统

**全本机运行**的法律咨询意见生成系统 —— 不装 Docker、不碰 CUDA、不调任何外部 API。

检索法条 → 规则校验 → 单次模型推理 → 校验闸门 → 渲染报告

<!-- 徽章用 shields.io 的**静态**形式（不查 GitHub API）：
     动态徽章（stars / build / license）在**私有仓库**下会显示 "repo not found"，
     因为 shields.io 读不到私有库。以后转公开了再换也不迟。

     ⚠️ 中文一律写成 **UTF-8 百分号编码**，不写字面中文。
     字面中文能不能渲染取决于客户端用什么编码发请求 —— 实测在 Windows 的
     GBK 环境下同一串会变成乱码（aria-label 显示成 "ÀëÏß×Ô¼ì"）。
     编码写死之后，浏览器、GitHub 渲染器、镜像、代理发什么都一样。 -->

![离线自检](https://img.shields.io/badge/%E7%A6%BB%E7%BA%BF%E8%87%AA%E6%A3%80-101%20%2B%2084%20%E9%A1%B9%E9%80%9A%E8%BF%87-brightgreen)
![法条库](https://img.shields.io/badge/%E6%B3%95%E6%9D%A1%E5%BA%93-1271%20%2B%20506%20%E6%9D%A1-blue)
![Python](https://img.shields.io/badge/Python-3.11~3.14-3776AB?logo=python&logoColor=white)
![Ollama](https://img.shields.io/badge/Ollama-qwen2.5%3A7b--instruct-000000?logo=ollama&logoColor=white)
![Java](https://img.shields.io/badge/Java-25-ED8B00?logo=openjdk&logoColor=white)
![Spring Boot](https://img.shields.io/badge/Spring%20Boot-4.1-6DB33F?logo=springboot&logoColor=white)
![Vue](https://img.shields.io/badge/Vue-3.5-4FC08D?logo=vuedotjs&logoColor=white)
![无 torch](https://img.shields.io/badge/%E6%97%A0%20torch-%E7%BA%AF%20Python%20%2B%20Ollama%20HTTP-informational)
![可见性](https://img.shields.io/badge/%E5%8F%AF%E8%A7%81%E6%80%A7-private-lightgrey)

---

## 它想解决什么

通用大模型在法律咨询上最危险的失败模式**不是"不回答"，而是"自信地答错"** ——
生成一份格式完整、看起来专业，但引用的法条与结论毫无关系的意见书。

本系统用三道红线把它挡住：

| 红线 | 做法 | 效果 |
|---|---|---|
| **模型不写文章，只填判断** | 模型只填 `met: yes/no/unclear` 这类字段，Markdown 由代码渲染 | 输出量从 2500+ token 降到 400~700，小模型也能用 |
| **模型不写法条，只选编号** | 只能从检索结果里选 `cited_ids`，原文由代码从库里取 | 「大前提」**物理上不可能**是编造的 |
| **库没覆盖就拒答** | 检索最高分低于门槛时**不调模型**，直接拒绝 | 杜绝"拿无关条文硬编错误意见" |

还有一条：**日期间隔由代码算，不交给模型**。实测模型会把「去年3月借款」
判成"已超过三年诉讼时效"（实际才一年多）—— 算术问题不该问语言模型。

## 四个部分

| 目录 | 职责 | 技术栈 |
|---|---|---|
| **`Legal Consultation/`** | Python 分析内核 —— **唯一有业务逻辑的地方** | Python 3.12 / httpx / jieba |
| `legal-backend/` | 网关：SSE 转发、报告与法条读取、路径穿越防护 | Java 25 / Spring Boot 4.1 |
| `legal-frontend/` | 前端：阶段时间线、报告渲染 | Vue 3.5 / Vite 8 / Element Plus |
| `downloads/` | 一次性数据获取与解析脚本（法条库的上游） | Python |

各部分有自己的 README，细节看那里：

- [分析内核](Legal%20Consultation/README.md) —— 检索层、提示词、法条库维护、标定方法
- [网关](legal-backend/README.md) —— SSE 逐条转发、422 透传、降级契约
- [前端](legal-frontend/README.md)

## 快速开始

```bash
# 1) 分析内核：建环境 + 跑离线自检（不需要模型，秒回）
cd "Legal Consultation"
.\scripts\setup.ps1

# 2) 拉模型（约 4.7GB）
ollama pull qwen2.5:7b-instruct

# 3) 问一句
.\scripts\run.bat "去年3月我借给朋友10万，说好3个月还，到现在一分没还，我能要回钱吗？"
```

只想看**检索到了什么、分数多少**（不调模型，秒回）：

```bash
.\scripts\run.bat -Search "你的问题"
```

## 现状

- **离线自检 101 项（民事）+ 84 项（刑事）全绿** —— 覆盖检索、规则、校验、渲染、时效计算
- **`tools/probe` 在 50 + 50 条真实案例上 49/50 过门槛**（2026-10-07 修 BM25 重复词
  累加后的数字）—— 两侧各掉的那 1 条（民事 n37 商标、刑事 k86 债权人撤销权）
  **本来就属于库外**，被拒正是对的：库里没有商标法，k86 是民法典的债权人撤销权。
- 法条库：民法典全量 **1260** 条 + 劳动合同法/民间借贷/民诉法 11 条 = **1271**；
  全量刑法 **505** 条 + 道路交通安全法 1 条 = **506**。均取自**权威原文**，非手写映射。
- 民事门槛 **27.7** / 刑事门槛 26.5 / 程序门槛 10.0，都按真实案例标定

### 已知短板（别当成"已完成"）

- 两侧门槛余量都**很薄**（民事 1.6 分 / 刑事 1.2 分，而刑事库外那一侧只剩 0.6 分），
  提问换种说法可能掉下去。**余量现已写成回归断言**（两条 `test_threshold_margins`）——
  余量本身没变宽多少，变的是它下一次被吃掉时会先报红，而不是等某次真实咨询被误拒。
- 民事侧有**切不掉的真重叠**：「房产赠与公证」（45.0 分）确实挂得上民法典赠与合同，
  分数高于门槛，这是部门法边界问题，不是标定没做好
- 刑事库**不含《刑事诉讼法》**，问「我哥被抓了怎么办」必然拒答
- **追诉时效**（刑法 87~89 条）**未实现** —— 与民事诉讼时效口径完全不同，宁可不给
- 罪名闸门有**盲区**：罪名词表来自刑法原文的「【】标记」，而一个条文只标一个罪名，
  第 114 条标了【放火罪】就认不出同条的决水/爆炸/以危险方法危害公共安全

## 一条经验

这个项目里**最贵的一课**是：瓶颈几乎从不在模型，而在**检索层和规则层**。

基准测试的失败曾"看起来像模型不行"，逐条查下来 22 条**全是规则问题** ——
一半是"正确条文已排进前列、只是被 BM25 的长度归一化压到门槛之下"，
一半是"口语与法言法语字面零重合"。补规则后，民事刑事双双 50/50，
而**模型一行没换**。

反过来也踩过坑：给检索加同义词是**有代价的**，每条规则的右值都会无条件注入查询，
一条为 A 场景写的规则会在 B 场景制造高分噪声。详见分析内核 README §5。

---

> ⚠️ **免责声明**：本系统输出由程序自动生成，仅供参考，不构成正式法律意见书，
> 亦不替代执业律师的个案审查。
>
> 仓库内 `Legal Consultation/logs/`、`out/` 为运行时产物，已在 `.gitignore` 中排除 ——
> 其中可能包含真实咨询内容，不应提交。
