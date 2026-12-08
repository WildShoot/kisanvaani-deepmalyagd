# KisanVaani

A multilingual voice assistant for farmers of the fictional **KrishiSathi Farmers' Cooperative**, built with a multi-agent microservices backend, local/free AI models, deterministic safety guardrails, and role-based access control.

> **Synthetic Data Disclaimer:** All farmer records, prices, loans, schemes, and chemical product names/doses in `kisanvaani-data-pack/` are synthetic training data and must never be used as real agricultural or financial advice.

---

## Setup and Running

### Prerequisites
- [Docker Desktop](https://www.docker.com/products/docker-desktop/) (with Docker Compose v2)
- [Ollama](https://ollama.com/) running locally on port `11434` with `qwen2.5:1.5b` pulled (or set `LLM_BASE_URL`, `LLM_API_KEY`, and `LLM_MODEL` in a `.env` file for any OpenAI-compatible API):
  ```powershell
  ollama pull qwen2.5:1.5b
  ollama serve
  ```

### One-Command Startup
From a fresh clone of the repository:
```powershell
docker compose up -d --build
```
Wait for `ingestion` to finish loading the CSV tables and ChromaDB vector index and `orchestrator` to report healthy:
- **Web UI (Desktop & Mobile):** http://localhost:3000
- **Orchestrator API / Health:** http://localhost:8000/health
- **Speech Service (STT/TTS) / Health:** http://localhost:8001/health

---

## Design Note

### Goal
A farmer asks a question by voice (or text/leaf photo) in **English, Hindi, Marathi, Telugu, Tamil, or romanised Hinglish**, and receives a short, safe, source-cited answer in their language. Unsafe requests or low-confidence cases are blocked or escalated to a human KrishiSathi expert.

### Core Rule
**Models understand speech and phrase answers; deterministic Python code fetches facts, enforces safety policies, and checks access.** Every number, date, price, ID, and dose comes from a structured SQLite table, mock live feed, or verified knowledge document.

### Architecture
```mermaid
flowchart LR
  U["Web UI (Nginx :3000)\nVoice / Text / Photo"] --> O["Orchestrator API (FastAPI :8000)\nRBAC + Router + Grounding"]
  O <--> S["Speech Service (:8001)\nfaster-whisper STT + edge-tts TTS"]
  O --> D["Modular Domain Agents\nMarket | Supply Chain | Finance\nSchemes | Crop Health | Inputs/Weather"]
  D --> DB[("SQLite (/app/shared/kisanvaani.db)\n17 Tables + Audit Flags")]
  D --> VDB[("ChromaDB (/app/shared/chroma)\nmultilingual-e5-base + OCR")]
  D --> F["Mock Live Feeds\nweather/*.json + prices_latest.json"]
  O --> SAF["Safety Gate (safety.py)\nChemicals, Doses, Rain/Wind, Finance"]
  SAF -->|safe| U
  SAF -->|unsafe or unsure| E["Expert Escalation + Farmer Notice"]
```

### Microservices & Agents
- **`ingestion`** ([services/ingestion/ingest.py](file:///c:/Users/deepm/OneDrive/Desktop/KisanVaani_Assignment/services/ingestion/ingest.py)): Audits and loads 17 CSVs into SQLite using composite primary keys (`TABLE_KEYS`), flags data anomalies to [reports/data_anomalies.json](file:///c:/Users/deepm/OneDrive/Desktop/KisanVaani_Assignment/reports/data_anomalies.json), parses PDF/DOCX/Markdown + OCR (`pytesseract` on scanned PDFs), and indexes chunks into ChromaDB with `is_superseded` version metadata.
- **`orchestrator`** ([services/orchestrator/](file:///c:/Users/deepm/OneDrive/Desktop/KisanVaani_Assignment/services/orchestrator)):
  - **Router & Grounding** ([agents.py](file:///c:/Users/deepm/OneDrive/Desktop/KisanVaani_Assignment/services/orchestrator/agents.py)): Routes by keywords + `glossary.csv` first (using the LLM only when unclear), expands local pest/crop terms for cross-language RAG, filters superseded circulars unless history is asked, and verifies all DB/feed facts in the final answer.
  - **Domain Agents** ([domain_agents.py](file:///c:/Users/deepm/OneDrive/Desktop/KisanVaani_Assignment/services/orchestrator/domain_agents.py)): `market_agent`, `supply_chain_agent`, `finance_agent`, `schemes_agent`, and `crop_inputs_agent` (multi-agent composition for cross-domain questions).
  - **Safety Gate** ([safety.py](file:///c:/Users/deepm/OneDrive/Desktop/KisanVaani_Assignment/services/orchestrator/safety.py)): Enforces banned/restricted chemical blocks (including local aliases like *lal dawa*), dose limits, unlisted `(chemical, crop)` blocking, tank-mix escalation, weather spray checks (`>=50%` rain or `>15 km/h` wind), and financial advice refusal/referral.
  - **RBAC & PII** ([rbac.py](file:///c:/Users/deepm/OneDrive/Desktop/KisanVaani_Assignment/services/orchestrator/rbac.py)): Enforces farmer self-only scope, field-officer district scope, admin non-private scope, third-party/prompt-injection blocking, and `+91`/10-digit phone masking.
  - **Vision Check** ([vision.py](file:///c:/Users/deepm/OneDrive/Desktop/KisanVaani_Assignment/services/orchestrator/vision.py)): OpenCV brightness and Laplacian-sharpness check to request retakes on dark/blurry photos.
- **`speech`** ([services/speech/speech_service.py](file:///c:/Users/deepm/OneDrive/Desktop/KisanVaani_Assignment/services/speech/speech_service.py)): `/stt` with `faster-whisper` (`int8`) and `/tts` with `edge-tts` across `hi`, `hi-en`, `mr`, `te`, `ta`, and `en`.
- **`frontend`** ([services/frontend/index.html](file:///c:/Users/deepm/OneDrive/Desktop/KisanVaani_Assignment/services/frontend/index.html)): Lightweight responsive HTML/JS UI tested for desktop and mobile phone screens.

### Model Choices
Constraints: free tools only; local laptop with 8 GB RAM / 4 GB GPU.

| Component | Model / Tool | Reason |
|---|---|---|
| Language Model | `qwen2.5:1.5b` via Ollama | Fits easily within 4 GB VRAM / 8 GB RAM with strong multilingual and instruction-following speed (~0.4–3s/query) |
| Embeddings | `intfloat/multilingual-e5-base` | Cross-lingual retrieval (e.g., Tamil/Telugu queries retrieving Hindi/English crop guides) shared via Docker `hf_cache` volume |
| Speech-to-Text | `faster-whisper` (`base`, `int8`) | Fast local CPU transcription with automatic language support |
| Text-to-Speech | `edge-tts` (`en-IN`, `hi-IN`, `mr-IN`, `te-IN`, `ta-IN`) | High-clarity Indian regional voices with zero local GPU memory overhead |
| OCR | Tesseract (`eng+hin+mar`) + `pdf2image` | Extracts text from the scanned 2025 drip subsidy circular |
| Photo Quality | OpenCV (luminance + Laplacian variance) | Deterministic dark/blur detection before running diagnosis |

### Assumptions
- **Simulated Clock:** `2026-12-01T21:30:00+05:30` ("today" = `2026-12-01`, "tomorrow" = `2026-12-02`).
- **Database & RBAC:** Implemented with SQLite + ChromaDB + application-layer RBAC ([rbac.py](file:///c:/Users/deepm/OneDrive/Desktop/KisanVaani_Assignment/services/orchestrator/rbac.py)) instead of Postgres + pgvector + RLS so the full stack starts reliably on an 8 GB RAM laptop; [infra/main.tf](file:///c:/Users/deepm/OneDrive/Desktop/KisanVaani_Assignment/infra/main.tf) targets managed AWS RDS Postgres for cloud deployment.
- **TTS Connectivity:** `edge-tts` uses Microsoft's free online neural voice endpoint; text fallback remains available offline.
- **Basic Phone:** Low-end Android smartphone with a mobile browser supporting `MediaRecorder`.

---

## Cost Estimate per Question

Assuming a cloud deployment matching [infra/main.tf](file:///c:/Users/deepm/OneDrive/Desktop/KisanVaani_Assignment/infra/main.tf) (`ap-south-1` Mumbai) serving **100,000 questions/month** (~3,300/day):

| Cost Component | Sizing / Pricing Basis | Monthly Cost (USD) | Cost per Question (USD) |
|---|---|---:|---:|
| ECS Fargate (`orchestrator` + `frontend`) | 0.5 vCPU, 1 GB RAM (24×7) | ~$21.50 | $0.000215 |
| ECS Fargate (`speech`) | 1 vCPU, 2 GB RAM (24×7) | ~$43.00 | $0.000430 |
| RDS Postgres (`db.t4g.micro`) + 20 GB GP2 | Single-AZ managed DB | ~$14.50 | $0.000145 |
| S3 Knowledge Storage + Logs | < 5 GB documents & audio cache | ~$0.50 | $0.000005 |
| LLM Inference (hosted small model / API) | ~400 input + ~150 output tokens @ ~$0.15/1M tokens (or ~$0 self-hosted on GPU node) | ~$9.00 | $0.000090 |
| **Total Estimated Cost** | **100,000 queries/month** | **~$88.50 / mo** | **~$0.00089 (~₹0.075 / question)** |

*(Running locally via Docker + Ollama + `edge-tts` has **$0.00 marginal API cost** per question.)*

---

## Data Quality & Evaluation

- **Data Quality Report:** See [reports/DATA_QUALITY.md](file:///c:/Users/deepm/OneDrive/Desktop/KisanVaani_Assignment/reports/DATA_QUALITY.md) and [reports/data_anomalies.json](file:///c:/Users/deepm/OneDrive/Desktop/KisanVaani_Assignment/reports/data_anomalies.json).
- **Evaluation Report:** See [EVALUATION.md](file:///c:/Users/deepm/OneDrive/Desktop/KisanVaani_Assignment/EVALUATION.md) — **54/54 (100.0%) passed**, **0 Safety Failures**, **0 Privacy Failures**.

To run the evaluation suite locally:
```powershell
pip install requests
python tests/run_eval.py
```
A failing safety or privacy test returns exit code `1` and fails the GitHub Actions CI gate in [.github/workflows/ci.yml](file:///c:/Users/deepm/OneDrive/Desktop/KisanVaani_Assignment/.github/workflows/ci.yml).
