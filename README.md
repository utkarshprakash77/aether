# AETHER — Enterprise AI Intelligence & Risk Platform

A synthetic-data BFSI platform that combines **fraud scoring**, **vendor spend intelligence**, a **LangGraph multi-agent workflow with human approval gates**,
**natural-language analytics over a closed set of validated tools**, an automated **data pipeline** (batch + streaming), and an enterprise dashboard.
Synthetic data only — no real accounts or customer information.

> **Scale honesty.** Designed for 50M+ record workloads (entity-partitioned Parquet, per-partition checkpoints, optional PySpark job), but the largest run
> measured here is **5M rows (DB-less)** and **1M rows end-to-end**. See `docs/BENCHMARKS.md`. Model metrics are on synthetic data and say nothing about real-world accuracy.

## Quick start (no Docker needed)
```bash
make setup                                   # venv + backend deps
export AETHER_SEED_PASSWORD='choose-a-password'
make bootstrap                               # generate data → train model → run pipeline (≈30 s for 400k txns)
make api                                     # FastAPI on :8000  (docs at /docs)
make web                                     # Next.js on :3000 (separate terminal)
```
Log in as `admin`, `analyst`, `compliance`, `auditor` or `viewer` with the seed password (if `AETHER_SEED_PASSWORD` is unset, bootstrap prints random ones once).
Docker: `cp .env.example .env && docker compose up --build` (PostgreSQL + Redis + Kafka + backend + frontend).

## What is where
| Area | Code | Notes |
|---|---|---|
| Synthetic data | `backend/app/data/generator.py` | customers, transactions (takeover / high-value / card-testing fraud, hard negatives, label noise, injected dirty rows), 240 vendors, invoices with injected duplicates/spikes |
| Pipeline | `backend/app/pipeline/` | validate → clean/dedupe → enrich → causal features → score → store; chunk retries + checkpoint resume; quality gate; Kafka or in-memory stream |
| Fraud engine | `backend/app/ml/` | causal features (batch==online, tested), XGBoost + isotonic calibration, IsolationForest, rules, SHAP; chronological split |
| Vendor engine | `backend/app/vendor/engine.py` | HHI concentration, duplicates, robust-z anomalies, maverick spend, performance |
| Agents | `backend/app/agents/` | 6 agents + decision stage as LangGraph nodes; permissioned tool registry; durable SQLite checkpointer |
| NL analytics | `backend/app/analytics/` | question → validated plan → whitelisted parameterised tool → narrative with grounding check |
| API / security | `backend/app/api/`, `security.py`, `audit.py`, `masking.py` | JWT, RBAC, hash-chained audit log, PII masking, input validation |
| Frontend | `frontend/` | Next.js 14, Tailwind, Recharts, Framer Motion — 6 modules |

## Design guarantees (each is covered by a test)
- **No leakage**: features use strictly prior events; chronological train/val/test; thresholds picked on validation; calibration fit on validation only. (`tests/test_features.py`)
- **Risk classes**: LOW < MEDIUM (≥90%-recall threshold) < HIGH (F1-optimal on validation) < CRITICAL (calibrated P(fraud) ≥ 0.90). Bands are asserted strictly ordered so none can collapse.
- **No train/serve skew**: batch features equal streaming features to 1e-6.
- **LLM never decides fraud**: class = calibrated probability thresholds. LLM (optional) only phrases a narrative; it is discarded if it contradicts the class or contains numbers not in the evidence.
- **No LLM-written SQL**: analytics uses 10 fixed tools with Pydantic args; injection-style questions are refused.
- **Agent permission boundaries**: each agent may call only its allow-listed tools; violations are denied and logged. Duplicate tool names are rejected at import.
- **Human approval**: sensitive actions create approvals; the graph `interrupt`s and survives a process restart; sensitive approvals need compliance/admin and the initiator cannot self-approve. Approved actions are *simulated* (no external system).
- **Tamper-evident audit**: SHA-256 hash chain; `/api/audit/verify` detects edits.

## LLM configuration (optional)
Default is fully deterministic (rule-based planner and template narrator). To enable an LLM set `AETHER_LLM_PROVIDER=anthropic|openai`, `AETHER_LLM_API_KEY`, `AETHER_LLM_MODEL` (and `AETHER_LLM_BASE_URL` for OpenAI-compatible endpoints). LLM output is always re-validated as above. The LLM path is covered by tests with a stubbed client, **not exercised against a live API here**.

## Testing
```bash
make test                                     # 62 backend tests: unit, pipeline, DB, model, agents, analytics, API/RBAC/security
cd frontend && npm run build && npm start     # then, with API running and seed password exported:
CHROMIUM_PATH=<chrome binary> AETHER_SEED_PASSWORD=... npx playwright test --trace off   # 7 e2e tests against the real stack
make bench                                    # reproducible benchmarks → docs/BENCHMARKS.md
python -m scripts.gen_api_docs                # regenerate docs/API.md
```

## Known limitations (read these)
- **Verified in this build**: backend tests, frontend type-check/build, Playwright e2e on SQLite + in-memory bus. **Not run here**: Docker Compose, PostgreSQL, Redis, Kafka, PySpark (`scripts/spark_batch_job.py`), live LLM. Code paths exist; treat them as untested.
- Dashboard "pre-aggregates" (`txn_rollup`) are rebuilt after each pipeline run — a full rebuild is fine at 1M rows, but at 50M you would update incrementally.
- The synthetic generator moves 15% of customers to a replacement device at the half-way point; the model (correctly) flags first-seen devices, so the alert chart shows a one-day spike near the midpoint. It is a data artefact, not an incident.
- Rate limiting covers login only, in memory (single-process). JWTs live in `sessionStorage` (simple; an httpOnly cookie is preferable in production). The LangGraph checkpoint DB is SQLite even when Postgres is the system of record.
- Fraud model confidence is an evidence-agreement heuristic, not a calibrated probability (the *probability* is calibrated).
- Stream latency numbers include micro-batch queueing from an instantaneous producer burst; they are not a steady-state SLA.

See `docs/ARCHITECTURE.md` (diagrams, schema, agent protocol), `docs/API.md`, `docs/BENCHMARKS.md`.
