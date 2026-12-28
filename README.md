# ReconAgent — Autonomous Payment Reconciliation & Ops Agent

ReconAgent is a production-grade, **deterministic, stateful AI workflow** built with **LangGraph**, **FastAPI**, **SQLAlchemy 2.0 (asyncpg)**, **Redis**, and **React + Tailwind CSS** that investigates payment gateway discrepancies (MDR + 18% GST overcharges, partial refund fee drift, bank cutoff UTR rollovers, COD remittance netting, and chargeback holds) and pauses for **Human-in-the-Loop (HITL)** approval before committing any ledger adjustment.

---

## System Architecture

```mermaid
flowchart LR
    U["Ops / Webhook / Bank PDF"] -->|"POST /api/v1/ingest + Idempotency-Key"| API["FastAPI API Gateway"]
    API -->|"1. Extract DiscrepancyEvent"| LLM["LLM Adapter (Gemini / Groq / OpenAI / DEMO_MODE)"]
    LLM -->|"2. Query Internal Ledger"| PG[("PostgreSQL / Neon\nOrders, Settlements, Bank Txns")]
    PG -->|"3. Fetch Gateway Truth\n(Tenacity Exponential Backoff)"| GW["/mock-gateway REST API\n(429/503 Fault Simulation)"]
    GW -->|"4. Exact Decimal Math"| MATH["reconciliation_math.py\n(Zero-Float Arithmetic)"]
    MATH -->|"5. Draft ResolutionPlan"| HITL{{"LangGraph HITL Interrupt\n(status = AWAITING_APPROVAL)"}}
    HITL -->|"Checkpoint Snapshot"| REDIS[("Redis / Upstash")]
    HITL -->|"POST /approve/{run_id}"| COMMIT["Atomic Ledger Transaction\n+ AuditLog"]
    HITL -->|"POST /reject/{run_id}"| REJECT["Mark REJECTED\n+ AuditLog"]
```

---

## Why I Built It This Way (Engineering Trade-offs)

1. **Deterministic LangGraph State Machine vs. Unconstrained ReAct Loop:**
   - Financial operations cannot tolerate non-deterministic tool-calling loops that might skip a check or hallucinate a step. LangGraph enforces a strict DAG (`INGEST -> SQL_CHECK -> GATEWAY_API -> DRAFT_PLAN -> PAUSED_HITL -> EXECUTED`) with typed state transitions and clean `NEEDS_MANUAL_REVIEW` fallbacks when external APIs exhaust retries.
2. **Python `Decimal` Engine vs. LLM Arithmetic:**
   - LLMs are strictly restricted to **unstructured-to-structured extraction** (`DiscrepancyEvent` via Pydantic JSON Schema). All financial math (MDR, 18% GST on MDR, partial refunds, and variance) is computed deterministically in `backend/app/services/reconciliation_math.py` using `Decimal` with `ROUND_HALF_UP`.
3. **Human-in-the-Loop (HITL) Interrupt Before Ledger Mutation:**
   - Writing a compensating double-entry ledger adjustment is an irreversible financial mutation. ReconAgent uses LangGraph's `interrupt_before=["execute_resolution"]`, persists state to PostgreSQL + Redis, and requires an explicit `/approve/{run_id}` call with an `Idempotency-Key` before committing.
4. **Idempotency & Neon Serverless Pool Tuning:**
   - Every `/ingest`, `/approve`, and `/reject` request is guarded by an `IdempotencyRecord` table + unique constraints on `LedgerAdjustment.idempotency_key` to prevent double postings.
   - SQLAlchemy is configured with `pool_pre_ping=True`, `pool_recycle=300`, `pool_size=5`, and `max_overflow=0` for Neon serverless PostgreSQL compatibility.

---

## Project Structure

```text
recon-agent/
├── backend/
│   ├── app/
│   │   ├── api/            # FastAPI routes & /mock-gateway fault-injection router
│   │   ├── core/           # Pydantic settings & structlog JSON logging
│   │   ├── db/             # SQLAlchemy 2.0 async models, Neon pool config, seed data
│   │   ├── graph/          # LangGraph state machine with HITL interrupt_before
│   │   ├── schemas/        # Strict Pydantic v2 contracts
│   │   ├── services/       # Decimal math engine, LLM adapter, PDF parser, Tenacity client, Redis
│   │   └── main.py         # FastAPI lifespan (auto-schema + seed)
│   ├── alembic/            # Async Alembic migration environment
│   ├── tests/              # Pytest suite (math, retries, idempotency, HITL e2e)
│   ├── Dockerfile
│   └── requirements.txt
├── frontend/               # React + Vite + Tailwind CSS FinOps Dashboard
├── docker-compose.yml      # Local full-stack (Postgres + Redis + FastAPI + React)
├── render.yaml             # Render.com free-tier Blueprint
└── .env.example
```

---

## Quickstart (Local)

### Option A: Docker Compose (Recommended)
```bash
docker compose up --build
```
- **Dashboard:** http://localhost:5173
- **API Docs (Swagger):** http://localhost:8000/docs
- **Health Check:** http://localhost:8000/healthz

### Option B: Run Backend & Tests Locally
```bash
cd backend
python -m venv .venv
# Windows: .venv\Scripts\activate  |  macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt
pytest tests -v
uvicorn app.main:app --reload
```

---

## Free-Tier Cloud Deployment Guide (Neon + Upstash + Render + Vercel)

1. **PostgreSQL (Neon):**
   - Create a free project on [Neon](https://neon.tech).
   - Copy the connection string and change the scheme to `postgresql+asyncpg://...`.
2. **Redis (Upstash):**
   - Create a free Redis database on [Upstash](https://upstash.com) and copy the `rediss://...` URL.
3. **Backend API (Render):**
   - Push this repo to GitHub and connect it on [Render](https://render.com) using `render.yaml`.
   - Set `DATABASE_URL`, `REDIS_URL`, and `DEMO_MODE=true` (or `DEMO_MODE=false` + `GEMINI_API_KEY` / `GROQ_API_KEY`).
4. **Frontend Dashboard (Vercel):**
   - Import `/frontend` on [Vercel](https://vercel.com) (Framework: Vite).
   - Set environment variable `VITE_API_BASE_URL` to your Render service URL (e.g., `https://reconagent-api.onrender.com`).
