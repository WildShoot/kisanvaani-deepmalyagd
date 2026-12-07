# KisanVaani

A multilingual voice assistant for farmers of the fictional KrishiSathi cooperative.

**Status (5 Dec): design stage.** Everything below is planned, not yet built.

## Setup and running
Not available yet. The target is one command: `docker compose up`.

## Design note

### Goal
A farmer asks by voice in their own language and hears a short, safe answer with its source. If the system is not sure, a human expert answers.

### Core rule
Models understand the question and handle speech. Code fetches facts, fills answer templates and enforces safety and access. Every number comes from a table or feed.

### Architecture
```mermaid
flowchart LR
  U[Web page: voice or text] --> G[gateway: login and roles]
  G <--> S[speech: STT and TTS]
  G --> A[assistant: orchestrator and agents]
  A --> DB[(Postgres + pgvector)]
  A --> R[(Redis: feeds)]
  A --> V[safety: checks every answer]
  V -->|safe| G
  V -->|unsafe or unsure| E[Expert ticket; farmer is told]
```

### Agents
The orchestrator routes by keywords and the glossary first, and uses the language model only when unclear. Agents are modules inside `assistant`: crop health, inputs and spraying, weather, market, supply chain, finance and schemes. A cross-topic question calls more than one agent. The safety check is a separate service.

### Models (to be tested)
Limits: free tools only; laptop with 8 GB RAM and a 4 GB GPU.

| Job | Choice | Reason |
|---|---|---|
| Speech to text | faster-whisper small (int8) | Runs locally on CPU |
| Text to speech | MMS-TTS | Covers the target languages; non-commercial licence |
| Language model | qwen2.5:1.5b via Ollama | Small enough for the GPU |
| Embeddings | multilingual-e5-small | Light, searches across languages |
| Photos | Blur and darkness check | Unclear or undiagnosed photos go to an expert |

### Languages
English, Hindi, Marathi, Telugu and Tamil, plus romanised Hindi-English. Hindi first. A language counts as supported only after it is tested.

### Safety and access
- Block banned and restricted chemicals, including local names.
- No dose above the limit or for an unlisted crop and chemical pair.
- No spraying advice when rain or wind breaks the policy.
- No loan or investment advice.
- Farmer identity comes from the login, never from the question.
- Farmers see their own records, officers their district, experts only escalated tickets. Enforced with Postgres row-level security.
- Names and phone numbers are masked in logs.

### Documents
Extract text, OCR the scanned circular, tag version and language, and search only current versions unless history is asked for.

### Build order
1. Load tables and feeds
2. Text question about price or order, with source
3. Hindi voice for the same (due 6 Dec)
4. Safety, roles, escalation
5. Remaining agents and document search
6. Evaluation, CI/CD, Terraform, cost estimate

### Risks
Limited memory; weak Telugu and Tamil quality; broken characters in Hindi and Marathi PDF text.

## Assumptions
- Dates: the email (5 to 8 Dec) is followed; the brief says 4 to 7 Dec.
- "Now" is 2026-12-01 21:30 IST.
- "Basic phone" means a low-end smartphone with a browser.
- For spraying questions about a later day, the whole proposed day's forecast is checked.

## Running the evaluation
Not available yet.
