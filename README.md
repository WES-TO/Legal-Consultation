# 乐宇法宝（Legal Consultation System）

**语言：** **中文** · [English](README.en.md)

一个支持本机离线运行的法律咨询意见生成系统，同时也接入了可选的云端 DeepSeek 模型和「法宝」对话助手。

![法条库](https://img.shields.io/badge/%E6%B3%95%E6%9D%A1%E5%BA%93-1270%20%2B%20506%20%2B%20308%20%E6%9D%A1-blue)
![Python](https://img.shields.io/badge/Python-3.12%20%2F%20FastAPI-3776AB?logo=python&logoColor=white)
![Ollama](https://img.shields.io/badge/Ollama-qwen2.5%3A7b--instruct-000000?logo=ollama&logoColor=white)
![Java](https://img.shields.io/badge/Java-25-ED8B00?logo=openjdk&logoColor=white)
![Spring Boot](https://img.shields.io/badge/Spring%20Boot-4.1-6DB33F?logo=springboot&logoColor=white)
![Vue](https://img.shields.io/badge/Vue-3.5-4FC08D?logo=vuedotjs&logoColor=white)
![MySQL](https://img.shields.io/badge/MySQL-8-4479A1?logo=mysql&logoColor=white)
![License](https://img.shields.io/badge/license-MIT-green)

版本更新记录见 [乐宇法宝 1.1 更新公告](乐宇法宝1.1更新公告.md)。

---

## 这个项目在做什么

直接拿通用大模型做法律问答，最常见的问题是它会编造法条编号、套用无关条文，或者把日期算错（比如把去年 3 月的借款算成已经过了 3 年诉讼时效）。

所以这个项目没有让模型自由发挥写整篇报告，而是把流程拆成几步，能交给代码的都交给代码：

```text
检索法条 → 规则校验 → 模型填结构化判断 → 校验闸门 → 代码模板渲染报告
```

| 环节 | 具体做法 | 目的 |
|---|---|---|
| 模型只填判断 | 模型按 JSON Schema 只输出 `met: yes/no/unclear` 等字段，Markdown 报告由代码拼装 | 单次输出从 2,500+ token 降到 400–700 token，7B 本地模型也能跑得比较快 |
| 法条由代码取 | 模型只能从检索候选里选 `cited_ids`，正文里的法条原文由代码直接从本地库读取 | 避免模型凭记忆编造法条 |
| 检索不够就拒答 | 最高分低于设定门槛时直接返回 `422`，不调用模型 | 减少拿无关条文硬凑答案的情况 |
| 日期由代码算 | 诉讼时效计算写在 `mvp/limitation.py` 里，不交给模型推算 | 避免模型算错时间间隔 |

---

## 整体结构

```mermaid
flowchart LR
    Browser["浏览器 / Vue 3 SPA"] -->|HTTP / SSE :8080| Gateway["Java 网关<br/>Spring Boot 4.1 (legal-backend)"]
    Gateway -->|JDBC| MySQL[("MySQL<br/>users / sessions / reports<br/>favorites / feedback / chat")]
    Gateway -->|分析 & 检索 :8000| PyCore["Python 分析内核<br/>FastAPI (Legal Consultation)"]
    Gateway -->|法宝自由对话| DeepSeek["云端 DeepSeek API"]
    PyCore -->|本地推理 & 向量 :11434| Ollama["本地 Ollama<br/>qwen2.5:7b-instruct / bge-m3"]
    PyCore -->|云端分析档| DeepSeek
    PyCore -->|只读加载| Norms[("法条库 JSONL<br/>民事 1270 / 刑事 506 / 程序 308")]
```

| 目录 | 说明 | 技术栈 |
|---|---|---|
| `Legal Consultation/` | Python 分析内核：三模式识别、混合检索、规则与时效计算、文档解析、校验与渲染 | Python 3.12 / FastAPI / `httpx` / `jieba` |
| `legal-backend/` | Java 网关（唯一对外端口 `:8080`）：SSE 转发、登录鉴权、MySQL 存储、法宝后端、管理端接口、静态前端托管 | Java 25 / Spring Boot 4.1 / JdbcTemplate / MySQL |
| `legal-frontend/` | 前端页面：咨询表单、SSE 进度展示、报告渲染导出、法条浏览、历史与收藏、法宝助手、管理端 | Vue 3.5 / TypeScript / Vite 8 / Element Plus / Pinia |
| `downloads/` | 法条库上游解析与门槛标定脚本 | Python |
| `scripts/` | 一键启停（`start-all` / `stop-all`）、前端构建同步、报告迁移脚本 | PowerShell / Batch / Python |

各子模块的细节在各自的文档里：
- [分析内核 README](Legal%20Consultation/README.md)
- [网关 README](legal-backend/README.md)
- [前端 README](legal-frontend/README.md)

---

## 主要功能

- **三种分析模式**：自动区分民事（门槛 `27.7`）、刑事（门槛 `26.5`）、刑事诉讼程序（门槛 `10.0`），各自配不同的法条库、提示词、Schema 和报告模板。
- **混合检索与加权**：以 BM25 和条号精确匹配为主，辅以 `bge-m3` 向量检索，加上同义词、核心条文和时效信号加权。
- **文档上传解析**：支持拖拽上传 PDF、`.docx`、`.txt`、`.md`（咨询字数上限 10,000 字），PDF 做了简单的去水印和断行拼接。
- **本地与云端模型切换**：默认走本地 Ollama（`qwen2.5:7b-instruct`），可选 DeepSeek。本地请求按队列串行执行并通过 SSE 推送排队状态；云端配了每日额度上限，异常时自动回落到本地。
- **「法宝」对话助手（v1.1）**：限定回答中国大陆法律相关问题，保留最近 20 轮上下文，每人每天限额 30 次；用户删除记录后管理端仍留痕可查。详见 [乐宇法宝 1.1 更新公告](乐宇法宝1.1更新公告.md)。
- **账号与管理端**：报告按人隔离，24 小时无操作自动退出；管理端包含统计、用户、报告、审计、额度、服务健康、法条库、收藏、反馈、法宝管理共 10 个模块。

### 法条库数据

| 文件 | 条文数 | 内容 | 门槛 |
|---|---:|---|---:|
| `articles.jsonl` | 1,270 | 《民法典》全量，加部分劳动合同法、民间借贷、民诉法条文 | `27.7` |
| `criminal.jsonl` | 506 | 《刑法》（2023 修正）全量 505 条 + 《道路交通安全法》第 119 条 | `26.5` |
| `procedure_criminal.jsonl` | 308 | 《刑事诉讼法》（2018 修正）全量 | `10.0` |

---

## 启动方式

### 1）只跑 Python 分析内核（命令行）

```powershell
# 建环境 + 跑离线自检（不需要启动模型）
cd "Legal Consultation"
.\scripts\setup.ps1

# 下载本地模型（约 4.7GB）
ollama pull qwen2.5:7b-instruct

# 提问
.\scripts\run.bat "去年3月我借给朋友10万，说好3个月还，到现在一分没还，我能要回钱吗？"

# 只看检索结果和分数，不调用模型
.\scripts\run.bat -Search "你的问题"
```

### 2）启动完整 Web 服务（Windows）

```powershell
# 1. 复制配置模板并填好本地 MySQL 信息与口令哈希
copy legal-backend\src\main\resources\application-local.yml.example legal-backend\application-local.yml

# 2. 用 legal-backend/src/main/resources/db/schema.sql 初始化 MySQL 表

# 3. 构建前端并同步到网关静态目录
.\scripts\build-frontend.ps1

# 4. 启动服务（Ollama 检查 → Python :8000 → Java 网关 :8080）
.\scripts\start-all.bat

# 停止本项目进程
.\scripts\stop-all.bat
```

局域网访问只开 `:8080` 就够了。`:8000` 和 `:11434` 都没有鉴权，别暴露到公网。口令和 API Key 放进已 gitignore 的 `application-local.yml` 或环境变量里。

---

## 开发踩坑与当前限制

### 几点经验
- **主要瓶颈在检索和规则**：在 50 民事 + 50 刑事的案例测试里，早期大部分失败都是召回没命中或者 BM25 长度归一化把分压低了。补规则后，没换模型通过率也明显上来了。
- **Spring SSE 推送**：直接写 `HttpServletResponse` 并关掉响应压缩，否则事件会被缓冲攒批，前端看不到实时进度。
- **越权返回码**：访问别人报告时统一返回 `404` 而不是 `403`，避免暴露报告是否存在。

### 已知限制
- 民事和刑事的门槛余量不大（大约 1.2–1.6 分），目前靠 `test_threshold_margins` 测试盯住，换太口语化的问法仍可能被拒答。
- 刑事追诉时效（刑法 87–89 条）还没做，口径和民事不同，先留空没硬写。
- 「法宝」助手目前只支持纯文本对话，上传文件需要在主咨询页用。

---

## 协议与声明

本项目采用 [MIT License](LICENSE)。

> 本系统生成的内容仅供参考，不构成正式法律意见，不能替代执业律师的判断。
