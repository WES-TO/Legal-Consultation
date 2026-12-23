# LeYu FaBao — Legal Consultation System

**Language:** [中文](README.md) · **English**

A traceable, deterministic **legal consultation & opinion-generation system** with an integrated legal assistant — runnable fully offline via Ollama, with optional cloud fallback via DeepSeek.

![Knowledge Base](https://img.shields.io/badge/statutes-1270%20%2B%20506%20%2B%20308-blue)
![Python](https://img.shields.io/badge/Python-3.12%20%2F%20FastAPI-3776AB?logo=python&logoColor=white)
![Ollama](https://img.shields.io/badge/Ollama-qwen2.5%3A7b--instruct-000000?logo=ollama&logoColor=white)
![Java](https://img.shields.io/badge/Java-25-ED8B00?logo=openjdk&logoColor=white)
![Spring Boot](https://img.shields.io/badge/Spring%20Boot-4.1-6DB33F?logo=springboot&logoColor=white)
![Vue](https://img.shields.io/badge/Vue-3.5-4FC08D?logo=vuedotjs&logoColor=white)
![MySQL](https://img.shields.io/badge/MySQL-8-4479A1?logo=mysql&logoColor=white)
![License](https://img.shields.io/badge/license-MIT-green)

> **Release Notes (Chinese):** [v1.1 Announcement](乐宇法宝1.1更新公告.md)

---

## Why This Project Exists

General-purpose LLMs often generate fluent, well-formatted legal replies with wrong or fabricated citations, or get simple date arithmetic wrong (for example, marking a 1-year-old loan as past China's 3-year statute of limitations).

Instead of letting an LLM draft free-form legal advice, this project splits the flow into deterministic steps:

```text
Statute Retrieval → Rule Checks → Constrained LLM Judgment → Verification Gate → Template Rendering
```

| Guardrail | Mechanism | Effect |
|---|---|---|
| **Judge, don't draft** | The LLM only fills constrained JSON fields (e.g., `met: yes/no/unclear`). Final Markdown reports are rendered by deterministic code templates. | Output shrinks from **2,500+ tokens to 400–700 tokens** (~72%–84% reduction), enabling fast local 7B inference. |
| **Select IDs, never write statutes** | The LLM may only reference `cited_ids` from the retrieved candidate set. Actual statutory text is injected directly from the authoritative JSONL store. | Fabricated citations in the major premise become **physically impossible**. |
| **Fail-closed on out-of-scope queries** | When top retrieval scores fall below calibrated thresholds, the gateway returns `422` **without calling the LLM**. | Eliminates forced answers based on unrelated statutes. |
| **Code-based date & limitation math** | Calendar arithmetic and limitation periods live in `mvp/limitation.py`, completely outside the LLM. | Prevents arithmetic errors on statute-of-limitations calculations. |

---

## Architecture

```mermaid
flowchart LR
    Browser["Browser / Vue 3 SPA"] -->|HTTP / SSE :8080| Gateway["Java Gateway<br/>Spring Boot 4.1 (legal-backend)"]
    Gateway -->|JDBC| MySQL[("MySQL<br/>users / sessions / reports<br/>favorites / feedback / chat")]
    Gateway -->|Analysis & Search :8000| PyCore["Python Core<br/>FastAPI (Legal Consultation)"]
    Gateway -->|Assistant Chat| DeepSeek["DeepSeek API (Optional)"]
    PyCore -->|Local Inference & Embeddings :11434| Ollama["Ollama<br/>qwen2.5:7b-instruct / bge-m3"]
    PyCore -->|Cloud Tier| DeepSeek
    PyCore -->|Read-only| Norms[("Authoritative Statutes (JSONL)<br/>Civil 1270 / Criminal 506 / Procedure 308")]
```

| Directory | Responsibility | Stack |
|---|---|---|
| **`Legal Consultation/`** | Core analysis engine: mode detection, hybrid retrieval, rule & limitation engines, document parsing, verification gate, rendering, model routing | Python 3.12, FastAPI, `httpx`, `jieba` |
| `legal-backend/` | Unified API gateway (single exposed port `:8080`): SSE pass-through, auth & sessions, MySQL persistence, per-user isolation, assistant backend, 10-module admin console, SPA hosting | Java 25, Spring Boot 4.1, JdbcTemplate, MySQL |
| `legal-frontend/` | Web UI: consultation form, live SSE stage timeline, report rendering & export, statute browser & score probe, history/favorites/feedback, floating assistant, admin console | Vue 3.5, TypeScript, Vite 8, Element Plus, Pinia |
| `downloads/` | One-off parsing & calibration scripts used to build the JSONL statute corpora from public authoritative texts | Python |
| `scripts/` | Start/stop orchestration (`start-all` / `stop-all`), frontend build sync, and migration utilities | PowerShell, Batch, Python |

---

## Key Features

- **Three-Mode Legal Analysis**: Automatic detection of **Civil** (threshold `27.7`), **Criminal** (`26.5`), and **Criminal Procedure** (`10.0`), each with dedicated corpora, prompts, JSON schemas, and report templates.
- **Hybrid Retrieval & Weighted Scoring**: BM25 + exact article-number matching as the backbone, supplemented by `bge-m3` embeddings, synonym expansion, core-provision boosts, and limitation-signal boosts.
- **Long Document Ingestion**: Drag-and-drop upload for **PDF / `.docx` / `.txt` / `.md`** (up to **10,000 characters**), with built-in PDF watermark stripping and Chinese line-wrap reconstruction.
- **Local/Cloud Model Routing & Resilience**: Local `qwen2.5:7b-instruct` via Ollama with optional DeepSeek cloud tier, serialized local queuing with live SSE `queued` updates, daily cloud quota circuit-breaking, and automatic fallback to local inference.
- **v1.1 Legal Assistant ("FaBao")**: Scoped to mainland China law, supporting 20-turn context, an independent 30-message daily quota per user, and soft-delete audit retention for administrators.
- **Security & Multi-Tenant Design**: Per-user report isolation (returns `404` instead of `403` to prevent existence probing), SHA-256 session tokens, 24-hour idle logout, BCrypt passwords, and username hashing before any cloud API calls.

### Statute Knowledge Base

| File | Articles | Coverage | Threshold |
|---|---:|---|---:|
| `articles.jsonl` | **1,270** | Full Civil Code + core provisions from Labor Contract Law, Private Lending, and Civil Procedure Law | `27.7` |
| `criminal.jsonl` | **506** | Full Criminal Law (2023 amendment) + Road Traffic Safety Law Art. 119 | `26.5` |
| `procedure_criminal.jsonl` | **308** | Full Criminal Procedure Law (2018 amendment) | `10.0` |

---

## Quick Start

### Option A: Python Core CLI (Fastest)

```powershell
# Create virtual environment and run offline self-tests (no LLM needed)
cd "Legal Consultation"
.\scripts\setup.ps1

# Pull local model (~4.7 GB)
ollama pull qwen2.5:7b-instruct

# Run a full analysis
.\scripts\run.bat "Last March I lent a friend 100,000 RMB due in 3 months and haven't been repaid. Can I recover it?"

# Retrieval-only probe (no LLM call, instant feedback)
.\scripts\run.bat -Search "your question here"
```

### Option B: Full Web Stack (Windows)

```powershell
# 1. Copy the config template and fill in your local MySQL / passphrase hash
copy legal-backend\src\main\resources\application-local.yml.example legal-backend\application-local.yml

# 2. Initialize MySQL schema using legal-backend/src/main/resources/db/schema.sql

# 3. Build frontend assets into the gateway static directory
.\scripts\build-frontend.ps1

# 4. Start Ollama check → Python (:8000) → Java Gateway (:8080)
.\scripts\start-all.bat

# Stop only this project's processes
.\scripts\stop-all.bat
```

> **Security note:** Expose only port `:8080` on a private LAN if needed. Ports `:8000` (Python core, unauthenticated) and `:11434` (Ollama, unauthenticated) should stay localhost-only. Keep all credentials and API keys in gitignored local config or environment variables.

---

## Engineering Takeaways & Known Limitations

### Key Lessons
- **Retrieval beats model size**: On a 50 civil + 50 criminal real-case benchmark, early failures were almost entirely caused by recall gaps or BM25 length normalization — fixing rules and boosting lifted pass rates dramatically without changing the 7B model.
- **SSE streaming in Spring**: Writing directly to `HttpServletResponse` with response compression disabled avoids event buffering so timeline updates stream in real time.

### Known Limitations
- **Thin threshold margins** (~`1.2–1.6` points), currently guarded by regression assertions (`test_threshold_margins`).
- **Criminal statute of limitations** (Criminal Law Arts. 87–89) is intentionally unimplemented because its rules differ significantly from civil limitation periods.
- **Assistant file uploads**: The v1.1 floating assistant supports text-only chat; use the main consultation page for document parsing.

---

## License & Disclaimer

Licensed under the [MIT License](LICENSE).

> ⚠️ **Disclaimer:** All outputs are automatically generated for informational and engineering demonstration purposes only. They do **not** constitute formal legal advice and do not replace review by a licensed attorney.
