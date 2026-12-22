# AETHER — Architecture

> Honesty note. Every number shown in the UI or reports is computed from the database at request time.
> Scale claims ("50M+ records") are **design targets**; the repo ships generators and a benchmark script,
> and `docs/BENCHMARKS.md` reports only what was measured on the hardware listed there.

## 1. System architecture

```mermaid
flowchart LR
  subgraph Sources
    G[Synthetic generator<br/>entity-partitioned Parquet]
    K[(Kafka topic<br/>aether.transactions)]
  end
  subgraph Pipeline["Data pipeline (Python / optional PySpark)"]
    I[Ingest] --> V[Validate] --> C[Clean + dedupe] --> T[Transform / enrich] --> F[Causal feature eng.] --> S[ML scoring] --> D[(Store)]
  end
  G -->|batch, per-partition chunks| I
  K -->|stream micro-batches, online feature store| V
  subgraph ML["Fraud engine"]
    R[Rules] --- X[XGBoost] --- A[IsolationForest] --- H[SHAP]
  end
  S --- ML
  D[(PostgreSQL / SQLite<br/>+ Parquet)] <--> API
  subgraph API["FastAPI (JWT + RBAC + audit)"]
    EP[REST routers] --> AG
    subgraph AG["LangGraph agents"]
      A1[1 Txn Intel] --> A2[2 Fraud] --> A3[3 Risk] --> Q[Decision queue] --> HG{{Human gate}} --> A6[6 Reporting/Compliance]
      A4[4 Vendor] --> Q
      A5[5 LLM Analytics]
    end
    AG --> TR[Tool registry<br/>per-agent allow-lists]
  end
  Redis[(Redis cache)] --- API
  UI[Next.js dashboard] --> EP
```

Why each technology is present:

| Tech | Purpose | Local fallback |
|---|---|---|
| FastAPI/Pydantic | typed REST + validation | – |
| PostgreSQL | system of record (compose) | SQLite (default; same SQLAlchemy Core code) |
| Parquet | analytical datasets, partitioned by customer bucket | – |
| Kafka | event-stream transport for streaming mode | in-process queue |
| Redis | dashboard aggregate cache | in-process TTL cache |
| PySpark | same validation/dedupe logic for datasets larger than one node's RAM (`scripts/spark_batch_job.py`) | pandas path |
| LangGraph | stateful multi-agent graph, checkpoints, `interrupt` approval gates | – |
| XGBoost / sklearn / SHAP | supervised scoring / anomaly score / explanations | – |

Key design decisions
1. **Entity partitioning.** Parquet is partitioned by `customer_id % P`. A partition holds a customer's full history, so causal features
   are computable per partition with no cross-partition shuffle; partitions are the unit of parallelism, retry and checkpoint
   (identical to a Kafka key-partitioned consumer or a Spark `repartition("customer_id")`).
2. **Leakage control.** Every behavioural feature uses *strictly prior* events of the same customer; labels never enter features;
   train/validation/test are a *chronological* split; thresholds are chosen on validation only; class weights come from train only.
   `tests/test_features.py` proves batch features equal online (stream) features and that a future event cannot change an earlier row's features.
3. **The LLM never decides.** Fraud class = XGBoost probability thresholds + rule/anomaly evidence. The LLM may only phrase a narrative
   from structured facts. NL analytics maps questions to a closed set of **parameterised tools** (Pydantic-validated); no LLM-written SQL exists in the codebase.
4. **Agents are real graph nodes** with typed I/O, retries, tool permission boundaries, persisted checkpoints, and a durable human-approval interrupt.

## 2. Repository structure

```
aether/
├── docker-compose.yml  .env.example  Makefile  README.md
├── docs/ ARCHITECTURE.md API.md BENCHMARKS.md
├── backend/
│   ├── app/
│   │   ├── config.py db.py security.py audit.py masking.py cache.py
│   │   ├── data/generator.py            # customers, transactions, vendors, invoices (+ dirty-data injection)
│   │   ├── pipeline/ validate.py batch.py stream.py bus.py
│   │   ├── ml/ features.py train.py scorer.py
│   │   ├── vendor/engine.py
│   │   ├── agents/ llm.py tools.py nodes.py graph.py registry.py
│   │   ├── analytics/ tools.py planner.py agent.py
│   │   ├── reporting/ builders.py
│   │   └── api/ routers (auth, overview, fraud, vendors, pipeline, agents, analytics, reports, audit)
│   ├── scripts/ bootstrap.py benchmark.py spark_batch_job.py
│   └── tests/
└── frontend/  (Next.js 14 · TS · Tailwind · Recharts · Framer Motion · Playwright)
```

## 3. Database schema (SQLAlchemy Core; identical on SQLite/Postgres)

| Table | Key columns |
|---|---|
| `users` | username, password_hash (bcrypt), role, active |
| `customers` | customer_id PK, account_number, card_last4, home_country, segment, account_age_days, credit_limit |
| `transactions` | txn_id PK, customer_id↑, ts↑, txn_date↑, txn_month, hour, dow, amount, merchant_id, merchant_category, country, channel, device_id, device_rooted, synthetic_fraud_label |
| `fraud_scores` | txn_id PK, fraud_prob↑, risk_class↑, anomaly_score, confidence, indicators(JSON), recommended_action, model_version |
| `cases` | case_id PK, txn_id, status, priority, workflow_id, assigned_to |
| `vendors` / `invoices` | vendor, category, tier, terms / invoice_number, po_number, amount, month, quarter, department, delivery_delay_days, quality_defect |
| `pipeline_runs` / `rejected_records` | kind, status, rows_in/valid/rejected/dupes/scored/stored, chunk checkpoint, stage_timings(JSON) |
| `model_registry` | version, metrics(JSON), thresholds(JSON), artifact_path, active |
| `agent_runs` / `agent_events` / `workflow_checkpoints` | workflow status+state / per-agent & per-tool events / per-node state snapshots |
| `approvals` | workflow_id, action, payload, status, requires_role, decided_by |
| `reports` / `analytics_queries` | markdown reports / NL query plan + result + timing |
| `audit_log` | actor, role, action, resource, detail, prev_hash, hash (SHA-256 chain) |

## 4. Agent communication design

Shared state (`WorkflowState`, a LangGraph `TypedDict`): `workflow_id, input, txn, intel, fraud, risk, decision, approval, report_id, failed, errors, messages[]`.
Each agent reads typed upstream outputs and returns a Pydantic-validated output stored under its own key, plus an `AgentMessage`
(`sender, recipient, kind, payload, ts`) appended to `messages` (append-reducer). Agents reach data **only** through `ToolRegistry.call(agent, tool, args)`,
which enforces the per-agent allow-list, validates args, times the call and writes a `tool_call` event.

```
txn_intel → fraud → risk → decision ──(needs approval?)──► human_gate (interrupt) ──► reporting
                                  └──────(no)─────────────────────────────────────────►
```
Failure: a node retries 3× with exponential backoff; after that `failed=True`, downstream agents skip, `reporting` records the failure.
Resume: `POST /approvals/{id}/decision` → `Command(resume=…)` on the same `thread_id` (SQLite checkpointer ⇒ survives restarts).

## 5. Roadmap (phases 1-10)
1 repo/infra → 2 synthetic data + schema → 3 ingestion/pipelines → 4 fraud model → 5 vendor engine → 6 agents → 7 NL analytics → 8 dashboard → 9 auth/audit/security → 10 tests, benchmarks, docs.
