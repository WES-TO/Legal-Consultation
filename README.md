# 乐宇法宝（Legal Consultation System）

**可溯源的三段论法律咨询意见生成与智能法务助手系统**（支持全本机离线运行，亦可协同云端 DeepSeek 模型）

> **English Summary**: *LeYu FaBao* is a traceable legal consultation and opinion-generation system built with **Python (FastAPI)**, **Java 25 (Spring Boot 4.1)**, **Vue 3**, **MySQL**, and **Ollama / DeepSeek**. Instead of letting LLMs freely draft legal advice, it enforces a deterministic pipeline: **retrieval → rule validation → constrained schema judgment → verification gate → template rendering**, eliminating fabricated statutory citations and cutting single-turn LLM output from **2,500+ tokens down to 400–700 tokens**.

![法条库](https://img.shields.io/badge/%E6%B3%95%E6%9D%A1%E5%BA%93-1270%20%2B%20506%20%2B%20308%20%E6%9D%A1-blue)
![Python](https://img.shields.io/badge/Python-3.12%20%2F%20FastAPI-3776AB?logo=python&logoColor=white)
![Ollama](https://img.shields.io/badge/Ollama-qwen2.5%3A7b--instruct-000000?logo=ollama&logoColor=white)
![Java](https://img.shields.io/badge/Java-25-ED8B00?logo=openjdk&logoColor=white)
![Spring Boot](https://img.shields.io/badge/Spring%20Boot-4.1-6DB33F?logo=springboot&logoColor=white)
![Vue](https://img.shields.io/badge/Vue-3.5-4FC08D?logo=vuedotjs&logoColor=white)
![MySQL](https://img.shields.io/badge/MySQL-8-4479A1?logo=mysql&logoColor=white)
![Version](https://img.shields.io/badge/release-v1.1-brightgreen)

📄 **版本更新**：[乐宇法宝 1.1 更新公告](乐宇法宝1.1更新公告.md)

---

## 核心理念：三道红线 + 代码算术层

通用大模型在法律咨询上最危险的失败模式**不是“答不出来”，而是“自信地答错”**——生成格式完整、看似专业，但法条与结论毫无关系的错误意见书，或在诉讼时效等日期计算上给出相反结论。

本项目通过确定性工程约束把幻觉挡在机制之外：

| 红线 | 做法 | 实际效果 |
|---|---|---|
| **模型只填判断，不写文章** | 按 JSON Schema 仅输出 `met: yes/no/unclear` 等结构化字段，Markdown 报告由代码模板渲染 | 输出量从 **2,500+ tokens 降至 400–700 tokens**（降低约 72%–84%），7B 本地模型也可稳定交互 |
| **模型只选编号，不写法条** | 模型只能从检索候选集中选择 `cited_ids`，原文由代码直接从权威法条库提取 | 「大前提」**物理上不可能**被模型编造 |
| **库外问题强制拒答** | 检索最高分低于标定门槛时**不调模型**，直接拦截返回 `422` | 杜绝“拿无关条文硬编错误意见” |
| **日期与时效由代码计算** | 独立规则与日历算术引擎（`mvp/limitation.py`），不交由 LLM 推算 | 避免模型误判“去年 3 月借款已过 3 年诉讼时效”等算术硬伤 |

---

## 系统架构

```mermaid
flowchart LR
    Browser["浏览器 / Vue 3 SPA"] -->|HTTP / SSE :8080| Gateway["Java 网关<br/>Spring Boot 4.1 (legal-backend)"]
    Gateway -->|JDBC| MySQL[("MySQL<br/>users / sessions / reports<br/>favorites / feedback / chat")]
    Gateway -->|分析 & 检索 :8000| PyCore["Python 分析内核<br/>FastAPI (Legal Consultation)"]
    Gateway -->|法宝自由对话| DeepSeek["云端 DeepSeek API"]
    PyCore -->|本地推理 & 向量 :11434| Ollama["本地 Ollama<br/>qwen2.5:7b-instruct / bge-m3"]
    PyCore -->|云端分析档| DeepSeek
    PyCore -->|只读加载| Norms[("权威法条库 JSONL<br/>民事 1270 / 刑事 506 / 程序 308")]
```

| 目录 | 职责 | 核心技术栈 |
|---|---|---|
| **`Legal Consultation/`** | Python 分析内核：三模式识别、混合检索、规则与时效引擎、文档解析、校验闸门、模板渲染、多模型路由 | Python 3.12 / FastAPI / `httpx` / `jieba` |
| `legal-backend/` | Java 统一网关（唯一对外入口 `:8080`）：SSE 透传、认证会话、MySQL 持久化、按人隔离、法宝后端、管理端治理、静态前端托管 | Java 25 / Spring Boot 4.1 / JdbcTemplate / MySQL |
| `legal-frontend/` | Web 前端：咨询、阶段时间线、报告渲染导出、法条浏览与探针、历史/收藏/反馈、法宝悬浮助手、管理端十板块 | Vue 3.5 / TypeScript / Vite 8 / Element Plus / Pinia |
| `downloads/` | 权威法条抓取、解析、条号反查与门槛标定工具（一次性上游脚本） | Python |
| `scripts/` | 一键启停（`start-all` / `stop-all`）、前端构建同步、历史报告迁库脚本 | PowerShell / Batch / Python |

各模块详细说明：
- [分析内核 README](Legal%20Consultation/README.md)（检索层、提示词、法条库维护与标定方法）
- [网关 README](legal-backend/README.md)（SSE 逐条转发、422 透传、降级与安全契约）
- [前端 README](legal-frontend/README.md)

---

## 核心功能一览

- **三模式自动识别与三段论分析**：自动判定 **民事**（门槛 `27.7`）/ **刑事**（门槛 `26.5`）/ **程序**（门槛 `10.0`），对应独立法条库、提示词、JSON Schema 与报告模板。
- **混合检索与三层加权**：BM25 + 条号精确命中为主干，辅以 `bge-m3` 向量补充检索，结合同义词扩展、核心条文加权与时效信号加权。
- **长文档解析**：支持拖拽上传 **PDF / `.docx` / `.txt` / `.md`**，咨询字数上限支持至 **10,000 字**，内置 PDF 去水印与中文断行拼接。
- **多模型协同与高可用降级**：支持本地 Ollama（`qwen2.5:7b-instruct`）与云端 DeepSeek 切换，具备串行排队 SSE 推送、每日额度熔断及云端异常自动回落本地机制。
- **「法宝」法律智能助手（v1.1 新增）**：限定中国大陆法律场景的右侧悬浮对话助手，支持 20 轮上下文、每日独立 30 次限额与软删除留痕审计。详见 [乐宇法宝 1.1 更新公告](乐宇法宝1.1更新公告.md)。
- **用户体系与管理端十板块**：支持按人隔离的历史报告/收藏/反馈、24 小时无操作自动登出，以及管理端全局统计、用户/报告/审计/额度/健康/法条/收藏/反馈/法宝管理。

### 法条知识库

| 法条库 | 条文数 | 覆盖范围 | 相关性门槛 |
|---|---:|---|---:|
| `articles.jsonl` | **1,270** | 《民法典》全量 + 劳动合同法 / 民间借贷 / 民诉法核心条文 | `27.7` |
| `criminal.jsonl` | **506** | 《刑法》（2023 修正）全量 505 条 + 《道路交通安全法》第 119 条 | `26.5` |
| `procedure_criminal.jsonl` | **308** | 《刑事诉讼法》（2018 修正）全量 | `10.0` |

---

## 快速开始

### 1）分析内核 CLI（最快体验）

```bash
# 建环境 + 跑离线自检（不需要模型，秒回）
cd "Legal Consultation"
.\scripts\setup.ps1

# 拉取本地模型（约 4.7GB）
ollama pull qwen2.5:7b-instruct

# 发起一次完整分析
.\scripts\run.bat "去年3月我借给朋友10万，说好3个月还，到现在一分没还，我能要回钱吗？"

# 仅查看检索结果与相关性分数（不调模型，秒回）
.\scripts\run.bat -Search "你的问题"
```

### 2）完整 Web 服务一键启停

```bash
# 构建前端并同步至网关静态目录
.\scripts\build-frontend.ps1

# 一键启动（检测 Ollama → 启动 Python :8000 → 启动 Java 网关 :8080）
.\scripts\start-all.bat

# 安全停止本项目相关进程
.\scripts\stop-all.bat
```

> **安全边界**：仅需对外/局域网开放 `:8080`；`:8000`（Python 无鉴权）与 `:11434`（Ollama 无鉴权）请勿暴露公网。敏感口令与云端密钥请通过外部配置文件（如已 gitignore 的 `application-local.yml`）或环境变量注入，**切勿提交到仓库**。

---

## 工程沉淀与已知限制

### 关键经验
- **瓶颈在检索层与规则层，而非模型**：50 民事 + 50 刑事真实案例基准测试中，早期失败几乎全部源于召回不足或 BM25 长度归一化压分；修规则后无需更换模型即可大幅提升通过率。
- **SSE 逐条实时推送**：Spring 侧直写 `HttpServletResponse` 并关闭响应压缩，避免事件攒批缓冲。
- **安全细节**：访问他人报告统一返回 `404` 而非 `403` 以防存在性探测；云端接口仅传用户名哈希。

### 已知局限
- 民事与刑事门槛余量较薄（约 `1.2–1.6` 分），已通过 `test_threshold_margins` 回归断言看守。
- 刑事**追诉时效**（刑法第 87–89 条）尚未实现，与民事诉讼时效口径不同，当前刻意留空。
- 「法宝」助手目前仅支持纯文本对话（文件上传解析请使用主咨询页），上下文上限 20 轮。

---

> ⚠️ **免责声明**：本系统所有分析报告与助手回答均由程序及语言模型自动生成，仅供参考，不构成正式法律意见书，亦不替代执业律师的个案审查。
