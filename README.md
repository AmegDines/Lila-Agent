# Lila — Sandboxed Voice-First Career & Task AI Agent

**Lila** is a privacy-focused, voice-first multi-agent workspace featuring a Daily Task Prioritizer, Weekly Learning Goal Tracker, 7-Day Performance Analyst, local CV Vault (RAG matching via ChromaDB), and a 1-on-1 Interview Studio.

---

## Key Features

- **Voice-First Experience (Male Voice & Auto-Greeting)**: Voice mode is active by default in both the main workspace (`/`) and the 1-on-1 Interview Studio (`/interview`). Speech-to-text uses **Groq Whisper** (`whisper-large-v3-turbo`); speech playback uses **Groq Orpheus TTS** with an automatic browser `speechSynthesis` male-voice fallback.
- **Multi-Agent Routing**:
  - **Daily Planner Agent**: Prioritizes tasks using Goal Alignment (45%), Urgency (35%), and Skill Impact (20%).
  - **Weekly Goal Agent**: Extracts and tracks weekly learning targets.
  - **Weekly Analyst Agent**: Audits 7-day task completion and mock interview scores.
  - **1-on-1 Interview Studio**: Matches your strongest CV to a target Job Description via ChromaDB vector similarity, asks progressive questions across 3 difficulty levels, scores answers (`0–10`), and generates tailored CV bullet-point edits.
- **Guardrails & Evaluations**:
  - Input validation blocks prompt injection, jailbreaks, unsafe requests, and oversized payloads before any LLM call.
  - Output guardrails redact API keys/secrets, strip markdown from spoken summaries, and clamp numeric scores/ranks.
  - **Langfuse** integration (`core/langfuse_eval.py`) traces LLM generations and logs evaluation scores (`GET /api/evals`), with zero-config no-op when Langfuse keys are omitted.

---

## Security & Privacy Guarantees

- **Zero Personal Data in Repository**: `.env`, `sandbox_vault/*` (SQLite DB, uploaded CVs, ChromaDB vectors), and caches are excluded via `.gitignore` and `.dockerignore`. Anyone cloning this repository starts with a clean, empty local vault.
- **Container Hardening (`docker-compose.yml`)**:
  - `read_only: true` root filesystem with size-limited `tmpfs` mounts (`/tmp`, `/home/sandboxuser`)
  - `cap_drop: [ALL]` and `security_opt: [no-new-privileges:true]`
  - Non-root container user (`sandboxuser`, UID `1000`)
  - Bound exclusively to `127.0.0.1:${HOST_PORT:-8501}:8501` (not exposed on public network interfaces)
  - Telemetry disabled (`HF_HUB_DISABLE_TELEMETRY=1`, `ANONYMIZED_TELEMETRY=False`, `CHROMA_TELEMETRY_IMPL=none`)
- **Application Hardening**:
  - `safe_sandbox_path()` prevents directory traversal, null-byte injection, and writes outside `sandbox_vault/cv_store`.
  - Strict CV upload validation (`.pdf`, `.docx`, `.txt`, `.md`, max `10 MB`) and audio upload cap (`25 MB`).
  - HTTP security headers (`X-Content-Type-Options: nosniff`, `X-Frame-Options: SAMEORIGIN`, `Referrer-Policy: no-referrer`, `Permissions-Policy`, and `Content-Security-Policy`).
  - XSS-safe Markdown sanitization via `DOMParser` tag/attribute allowlisting in the frontend.
  - Secret redaction (`gsk_*`, `AIza*`, `sk-*`, `Bearer` tokens) in inputs, outputs, and error responses.

---

## Quick Start (Docker Compose)

1. **Clone the repository**:
   ```bash
   git clone https://github.com/AmegDines/Lila-Agent.git
   cd Lila-Agent
   ```

2. **Create your `.env` file** from `.env.example` and add your API key(s):
   ```bash
   cp .env.example .env
   ```
   Edit `.env` (never commit this file):
   ```dotenv
   GROQ_API_KEY=your_groq_api_key
   GEMINI_API_KEY=your_google_ai_studio_key
   GEMINI_MODEL=gemini-2.5-flash
   HOST_PORT=8501
   SANDBOX_DIR=sandbox_vault
   # Optional: Langfuse observability & evaluation
   LANGFUSE_PUBLIC_KEY=
   LANGFUSE_SECRET_KEY=
   LANGFUSE_HOST=https://cloud.langfuse.com
   ```
   > At least one of `GROQ_API_KEY` or `GEMINI_API_KEY` is required for AI chat and interview features. `GROQ_API_KEY` enables cloud Whisper speech-to-text and Orpheus TTS.

3. **Create persistent local vault directories**:
   ```bash
   mkdir -p sandbox_vault/cv_store sandbox_vault/chroma_db
   ```

4. **Build and start**:
   ```bash
   docker compose up --build
   ```

5. **Open in browser**:
   - Main Workspace: [http://127.0.0.1:8501](http://127.0.0.1:8501)
   - 1-on-1 Interview Studio: [http://127.0.0.1:8501/interview](http://127.0.0.1:8501/interview)
   - Live Evaluations & Telemetry: [http://127.0.0.1:8501/api/evals](http://127.0.0.1:8501/api/evals)

---

## Project Structure

```text
Lila/
├── app/
│   ├── main.py               # FastAPI app factory, lifespan, middleware
│   ├── core/                 # Config, sandbox path guard, logging, security headers
│   ├── api/                  # Modular routers (pages, workspace, cv, agents)
│   ├── agents/               # Multi-agent orchestrator & Groq/Gemini LLM router
│   ├── services/             # Database, CV vault, voice engine, guardrails, evals, Langfuse
│   └── schemas/              # Pydantic request models
├── static/                   # Main workspace & 1-on-1 Interview Studio UI
├── tests/                    # Automated unit, integration, guardrail, and eval tests
├── .github/workflows/ci.yml  # GitHub Actions CI pipeline
├── Dockerfile
├── docker-compose.yml
├── pyproject.toml
└── requirements.txt
```

## Local Python Run (Without Docker)

Use Python 3.11+ and install dependencies:
```bash
pip install -r requirements.txt
cp .env.example .env
python -m uvicorn app.main:app --host 127.0.0.1 --port 8501
```

---

## Running Tests & Evaluations

```bash
python -m pytest -v
```
All unit, integration, guardrail, RAG Precision@1, and Langfuse evaluation tests run in an isolated temporary directory (`tmp_path`) without modifying `sandbox_vault/`.

---

## Memory & Dependency Footprint

- **Local RAM Usage (Measured)**:
  - **Idle server (`app.main` + ChromaDB init)**: `~154 MB` RSS (`143.2 MB` after app import, `154.1 MB` after ChromaDB init).
  - **Active CV embedding / ONNX inference**: expects `~250–350 MB` total RSS (since `torch` and `sentence-transformers` were removed in favor of ChromaDB's lightweight ONNX `DefaultEmbeddingFunction`).
- **Required vs. Optional Packages (`requirements.txt`)**:
  - **Core Runtime (Required)**: `fastapi`, `uvicorn[standard]`, `python-multipart`, `pydantic`, `python-dotenv`
  - **AI & Voice**: `groq` (required for Groq LLM + Whisper STT + Orpheus TTS), `google-genai` (optional — only needed for Gemini fallback)
  - **CV Vault & RAG**: `chromadb` (ONNX `DefaultEmbeddingFunction`), `pymupdf` (optional if you don't upload `.pdf` CVs), `python-docx` (optional if you don't upload `.docx` CVs)
  - **Observability**: `langfuse` (optional — only needed if `LANGFUSE_PUBLIC_KEY` / `LANGFUSE_SECRET_KEY` are set)
