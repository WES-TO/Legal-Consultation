# LeYu FaBao (Legal Consultation System)

[中文](README.md) · **English**

[![License: MIT](https://img.shields.io/badge/license-MIT-green?style=flat-square)](LICENSE)
![Python](https://img.shields.io/badge/Python-3.12%20%7C%20FastAPI-3776AB?style=flat-square)
![Java](https://img.shields.io/badge/Java-25%20%7C%20Spring%20Boot%204.1-ED8B00?style=flat-square)
![Vue](https://img.shields.io/badge/Vue-3.5%20%7C%20Vite%208-4FC08D?style=flat-square)
![MySQL](https://img.shields.io/badge/MySQL-8-4479A1?style=flat-square)

A legal consultation and opinion-generation system covering mainland China civil, criminal, and criminal procedure scenarios. It runs offline via Ollama (`qwen2.5:7b-instruct`) by default, with optional DeepSeek API integration.

The language model is scoped to structured element assessment and candidate statute ID selection. Statutory text retrieval, date and statute-of-limitations calculation, validation checks, and Markdown report rendering are executed in application code, reducing single-turn output from 2,500+ tokens to 400–700 tokens (~72%–84% reduction).

```mermaid
flowchart LR
    Browser["Browser (Vue 3 SPA)"] -->|HTTP / SSE :8080| Gateway["Java Gateway<br/>Spring Boot 4.1"]
    Gateway -->|JdbcTemplate| MySQL[("MySQL<br/>8 tables")]
    Gateway -->|Analysis / Search :8000| Core["Python Core<br/>FastAPI + jieba"]
    Gateway -->|Assistant Chat| DeepSeek["DeepSeek API (optional)"]
    Core -->|Inference / Embeddings :11434| Ollama["Ollama<br/>qwen2.5:7b-instruct / bge-m3"]
    Core -->|Cloud Tier| DeepSeek
    Core -->|Read-only| Norms[("JSONL Statute Corpora<br/>1271 / 506 / 308 records")]
```

---

## Screenshots

| Consultation | Report (Verbatim Citations) |
|---|---|
| ![Consultation Page](docs/screenshots/consult.png) | ![Report Detail Page](docs/screenshots/report.png) |

| Retrieval Score Probe | Statute Browser |
|---|---|
| ![Retrieval Probe](docs/screenshots/probe.png) | ![Statute Browser](docs/screenshots/norms.png) |

<details>
<summary>Floating Assistant ("FaBao") — Click to expand</summary>

<img src="docs/screenshots/assistant.png" alt="FaBao Assistant" width="420" />

</details>

---

## Quick Start

### 1. Run the Python Analysis Core

```powershell
cd "Legal Consultation"
.\scripts\setup.ps1

# Pull local model (~4.7 GB)
ollama pull qwen2.5:7b-instruct

# Execute an analysis query
.\scripts\run.bat "Last March I lent a friend 100,000 RMB due in 3 months and haven't been repaid. Can I recover it?"

# Run retrieval scoring only (skips LLM inference)
.\scripts\run.bat -Search "your question"
```

### 2. Start the Full Web Stack (Windows)

Prerequisites: Python 3.12, Java 25 (Maven), Node.js, MySQL 8, and Ollama.

```powershell
# 1) Copy config template and set MySQL credentials and passphrase hashes
copy legal-backend\src\main\resources\application-local.yml.example legal-backend\application-local.yml

# 2) Initialize database schema (schema.sql includes CREATE DATABASE and USE)
Get-Content -Encoding UTF8 "legal-backend\src\main\resources\db\schema.sql" | mysql -u root -p

# 3) Build frontend assets into the gateway static directory
.\scripts\build-frontend.ps1

# 4) Start services: Ollama check -> Python :8000 -> Java gateway :8080
.\scripts\start-all.bat

# Stop project processes
.\scripts\stop-all.bat
```

Expose only port `:8080` on a private LAN. Ports `:8000` and `:11434` do not enforce authentication and remain bound to localhost.

---

## Architecture Notes

The analysis pipeline executes five fixed stages: `statute retrieval -> rule checks -> single LLM inference -> verification gate -> template rendering`.

| Concern | Implementation | Location |
|---|---|---|
| Citation accuracy | The model may only select `cited_ids` from retrieved candidates; statutory text is read verbatim from local JSONL corpora | `mvp/verify.py`, `mvp/render.py` |
| Latency and output control | The model returns JSON Schema fields (`met: yes/no/unclear`); Markdown reports are rendered from templates | `prompts/`, `schema/`, `mvp/render.py` |
| Out-of-scope handling | Queries scoring below the mode threshold return `422` without invoking the model | `mvp/modes.py`, `mvp/config.py` |
| Statute-of-limitations calculation | Calendar arithmetic and Civil Code suspension/interruption rules execute in a dedicated Python module | `mvp/limitation.py` |
| Minimal Python dependencies | Core requires only `httpx` and `jieba` (`pypdf` optional for PDF parsing); no `torch` | `Legal Consultation/requirements.txt` |
| Minimal Java gateway | Includes `web`, `jdbc`, `validation`, and `spring-security-crypto` (BCrypt only); omits JPA, MyBatis, and Redis | `legal-backend/pom.xml` |

---

## Project Structure

```text
.
├─ Legal Consultation/    # Python analysis core (api.py, mvp/, prompts/, schema/, data/norms/, tests/, tools/)
├─ legal-backend/         # Java 25 + Spring Boot 4.1.0 gateway (auth/, db/, proxy/, web/, admin/)
├─ legal-frontend/        # Vue 3.5 + TypeScript + Vite 8 + Element Plus SPA
├─ downloads/             # Upstream statute parsing and threshold calibration scripts
├─ scripts/               # start-all / stop-all / build-frontend / migrate_reports
├─ admin-design/          # Static admin UI prototypes
├─ LICENSE                # MIT License
└─ 乐宇法宝1.1更新公告.md   # v1.1 release notes (Chinese)
```

Module documentation: [Python Core](Legal%20Consultation/README.md) · [Gateway](legal-backend/README.md) · [Frontend](legal-frontend/README.md)

### Statute Corpora (2,085 Records)

Counts reflect valid JSON records in each file:

| File | Records | Coverage | Threshold |
|---|---:|---|---:|
| `data/norms/articles.jsonl` | 1,271 | Full Civil Code plus selected Labor Contract Law, Private Lending, and Civil Procedure provisions | `27.7` |
| `data/norms/criminal.jsonl` | 506 | Full Criminal Law (2023 amendment, 505 records) and Road Traffic Safety Law Art. 119 | `26.5` |
| `data/norms/procedure_criminal.jsonl` | 308 | Full Criminal Procedure Law (2018 amendment) | `10.0` |

### v1.1 Assistant ("FaBao")

A side-panel chat assistant independent of the main analysis pipeline. Scoped to mainland China law with a 20-turn context window and a 30-message daily quota per user. User deletions perform soft deletes so administrative audit history remains intact.

---

## Configuration

Python environment variables (template: `Legal Consultation/.env.example`):

| Variable | Default | Description |
|---|---|---|
| `OLLAMA_HOST` | `http://127.0.0.1:11434` | Ollama endpoint URL |
| `LEGAL_MODEL` | `qwen2.5:7b-instruct` | Local inference model name |
| `LEGAL_NUM_CTX` | `8192` | Context window size (lower to `4096` on memory-constrained hosts) |
| `LEGAL_NUM_PREDICT` | `1600` | Maximum generated tokens per call |
| `LEGAL_LLM_TIMEOUT` | `600` | Inference timeout in seconds; Java `proxy-timeout-seconds` must exceed this (set to `660`) |
| `LEGAL_DAILY_CLOUD_CALLS` | `30` | Global daily cloud API call cap |
| `LEGAL_DOC_MAX_CHARS` | `4000` | Long document ingestion cap |
| `DEEPSEEK_API_KEY` | empty | Optional; local analysis remains functional when unset |

Java credentials (MySQL datasource and SHA-256 passphrase hashes) belong in gitignored `legal-backend/application-local.yml`. Template: [application-local.yml.example](legal-backend/src/main/resources/application-local.yml.example).

---

## Tests

```powershell
cd "Legal Consultation"
.\.venv\Scripts\python.exe -m pytest tests/
```

---

## License & Disclaimer

Licensed under the [MIT License](LICENSE).

Outputs are generated automatically for reference purposes only and do not constitute formal legal advice or replace review by a licensed attorney.
