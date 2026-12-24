# 乐宇法宝（Legal Consultation System）

**中文** · [English](README.en.md)

[![License: MIT](https://img.shields.io/badge/license-MIT-green?style=flat-square)](LICENSE)
![Python](https://img.shields.io/badge/Python-3.12%20%7C%20FastAPI-3776AB?style=flat-square)
![Java](https://img.shields.io/badge/Java-25%20%7C%20Spring%20Boot%204.1-ED8B00?style=flat-square)
![Vue](https://img.shields.io/badge/Vue-3.5%20%7C%20Vite%208-4FC08D?style=flat-square)
![MySQL](https://img.shields.io/badge/MySQL-8-4479A1?style=flat-square)

面向中国大陆民事、刑事与刑事诉讼程序场景的法律咨询意见生成系统。默认通过本机 Ollama（`qwen2.5:7b-instruct`）离线运行，并支持按需接入 DeepSeek API。

系统将语言模型的职责限定在结构化要件判断与候选法条编号选择，法条原文提取、日期与诉讼时效计算、结果校验及报告渲染均由程序执行，单次推理输出控制在 400–700 token（相较自由生成整篇报告的 2,500+ token 降低约 72%–84%）。

```mermaid
flowchart LR
    Browser["浏览器 (Vue 3 SPA)"] -->|HTTP / SSE :8080| Gateway["Java 网关<br/>Spring Boot 4.1"]
    Gateway -->|JdbcTemplate| MySQL[("MySQL<br/>8 张业务表")]
    Gateway -->|分析 / 检索 :8000| Core["Python 内核<br/>FastAPI + jieba"]
    Gateway -->|法宝对话| DeepSeek["DeepSeek API (可选)"]
    Core -->|推理 / 向量 :11434| Ollama["Ollama<br/>qwen2.5:7b-instruct / bge-m3"]
    Core -->|云端档| DeepSeek
    Core -->|只读| Norms[("JSONL 法条库<br/>1271 / 506 / 308 条")]
```

---

## 界面预览

| 法律咨询 | 报告详情（原文引用） |
|---|---|
| ![法律咨询页](docs/screenshots/consult.png) | ![报告详情页](docs/screenshots/report.png) |

| 法条库探针（相关性打分与门槛） | 法条库浏览 |
|---|---|
| ![法条库探针](docs/screenshots/probe.png) | ![法条库浏览](docs/screenshots/norms.png) |

<details>
<summary>「法宝」对话助手（点击展开）</summary>

<img src="docs/screenshots/assistant.png" alt="法宝对话助手" width="420" />

</details>

---

## 快速开始

### 1. 运行 Python 分析内核

```powershell
cd "Legal Consultation"
.\scripts\setup.ps1

# 拉取本地模型（约 4.7 GB）
ollama pull qwen2.5:7b-instruct

# 发起一次咨询分析
.\scripts\run.bat "去年3月我借给朋友10万，说好3个月还，到现在一分没还，我能要回钱吗？"

# 仅执行检索并输出相关性得分（不调用模型）
.\scripts\run.bat -Search "你的问题"
```

### 2. 启动完整 Web 服务（Windows）

前置依赖：Python 3.12、Java 25（Maven）、Node.js、MySQL 8 与 Ollama。

```powershell
# 1) 复制本地配置模板，配置 MySQL 连接与访问口令哈希
copy legal-backend\src\main\resources\application-local.yml.example legal-backend\application-local.yml

# 2) 初始化数据库表结构（schema.sql 内置 CREATE DATABASE 与 USE）
Get-Content -Encoding UTF8 "legal-backend\src\main\resources\db\schema.sql" | mysql -u root -p

# 3) 构建前端产物并同步至网关静态资源目录
.\scripts\build-frontend.ps1

# 4) 按序启动服务：Ollama 检查 → Python :8000 → Java 网关 :8080
.\scripts\start-all.bat

# 停止本项目启动的进程
.\scripts\stop-all.bat
```

局域网部署时仅需放行 `:8080`；`:8000` 与 `:11434` 未启用鉴权，仅监听本机回环地址。

---

## 架构设计要点

分析流水线由五个固定阶段组成：`法条检索 → 规则检查 → 单次模型推理 → 校验闸门 → 模板渲染`。

| 关注点 | 实现方案 | 相关模块 |
|---|---|---|
| 法条引用准确性 | 模型仅可从检索候选集中返回 `cited_ids`，报告中的法条原文由程序从本地 JSONL 直接读取 | `mvp/verify.py`, `mvp/render.py` |
| 推理效率与可控性 | 模型按 JSON Schema 输出 `met: yes/no/unclear` 等结构化字段，Markdown 报告由模板渲染 | `prompts/`, `schema/`, `mvp/render.py` |
| 域外问题拦截 | 最高检索得分低于对应模式门槛时直接返回 `422`，跳过模型调用 | `mvp/modes.py`, `mvp/config.py` |
| 诉讼时效计算 | 日历差值计算及《民法典》时效中止/中断规则由独立模块实现 | `mvp/limitation.py` |
| Python 依赖精简 | 核心依赖仅为 `httpx` 与 `jieba`（PDF 解析可选安装 `pypdf`），不引入 `torch` | `Legal Consultation/requirements.txt` |
| Java 网关精简 | 仅引入 `web`、`jdbc`、`validation` 与 `spring-security-crypto`（仅 BCrypt），不引入 JPA / MyBatis / Redis | `legal-backend/pom.xml` |

---

## 目录结构

```text
.
├─ Legal Consultation/    # Python 分析内核（api.py, mvp/, prompts/, schema/, data/norms/, tests/, tools/）
├─ legal-backend/         # Java 25 + Spring Boot 4.1.0 网关（auth/, db/, proxy/, web/, admin/）
├─ legal-frontend/        # Vue 3.5 + TypeScript + Vite 8 + Element Plus 前端
├─ downloads/             # 法条原始文本解析与门槛标定脚本
├─ scripts/               # start-all / stop-all / build-frontend / migrate_reports
├─ admin-design/          # 管理端静态原型
├─ LICENSE                # MIT License
└─ 乐宇法宝1.1更新公告.md   # v1.1 更新说明（法宝助手与管理端）
```

子模块文档：[分析内核 README](Legal%20Consultation/README.md) · [网关 README](legal-backend/README.md) · [前端 README](legal-frontend/README.md)

### 法条语料库（共 2,085 条）

按各 JSONL 文件内合法 JSON 记录统计：

| 文件 | 条文数 | 覆盖范围 | 相关性门槛 |
|---|---:|---|---:|
| `data/norms/articles.jsonl` | 1,271 | 《民法典》全量及劳动合同法、民间借贷、民诉法部分条文 | `27.7` |
| `data/norms/criminal.jsonl` | 506 | 《刑法》（2023 修正）505 条及《道路交通安全法》第 119 条 | `26.5` |
| `data/norms/procedure_criminal.jsonl` | 308 | 《刑事诉讼法》（2018 修正）全量 | `10.0` |

### v1.1「法宝」对话助手

独立于三段论分析流水线的侧边悬浮对话助手，限定回答中国大陆法律相关问题，支持最近 20 轮上下文与每人每日 30 次独立配额。用户删除对话仅执行软删除，管理端保留完整记录用于审计追溯。详情见 [乐宇法宝 1.1 更新公告](乐宇法宝1.1更新公告.md)。

---

## 配置说明

Python 环境变量（模板见 `Legal Consultation/.env.example`）：

| 变量 | 默认值 | 说明 |
|---|---|---|
| `OLLAMA_HOST` | `http://127.0.0.1:11434` | Ollama 服务地址 |
| `LEGAL_MODEL` | `qwen2.5:7b-instruct` | 本地推理模型名称 |
| `LEGAL_NUM_CTX` | `8192` | 上下文窗口大小（内存受限时可调至 `4096`） |
| `LEGAL_NUM_PREDICT` | `1600` | 单次最大生成 token 数 |
| `LEGAL_LLM_TIMEOUT` | `600` | 推理超时时间（秒）；Java 网关 `proxy-timeout-seconds` 须高于此值（当前为 `660`） |
| `LEGAL_DAILY_CLOUD_CALLS` | `30` | 全局云端每日调用上限 |
| `LEGAL_DOC_MAX_CHARS` | `4000` | 长文档解析截取上限 |
| `DEEPSEEK_API_KEY` | 空 | 可选；未配置时不影响本地分析，法宝对话接口返回未配置提示 |

Java 侧敏感配置（MySQL 连接信息与访问口令 SHA-256 哈希）置于已 gitignore 的 `legal-backend/application-local.yml`，参考模板见 [application-local.yml.example](legal-backend/src/main/resources/application-local.yml.example)。

---

## 测试

```powershell
cd "Legal Consultation"
.\.venv\Scripts\python.exe -m pytest tests/
```

---

## 许可与免责声明

本项目基于 [MIT License](LICENSE) 发布。

系统输出由程序与语言模型自动生成，仅供参考，不构成正式法律意见书，亦不替代执业律师的专业审查。
