# AETHER REST API

Generated from the FastAPI OpenAPI schema (`python -m scripts.gen_api_docs`). Interactive docs: `http://localhost:8000/docs`.

All endpoints except `/api/health` and `POST /api/auth/login` require `Authorization: Bearer <JWT>`.

## Roles → permissions
| role | permissions |
|---|---|
| admin | agents:read, analytics:query, approvals:decide, approvals:decide_sensitive, approvals:read, audit:read, dashboard:read, fraud:read, pii:view, pipeline:read, pipeline:run, reports:create, reports:read, users:manage, vendor:read, workflow:run |
| compliance_officer | agents:read, analytics:query, approvals:decide, approvals:decide_sensitive, approvals:read, audit:read, dashboard:read, fraud:read, pii:view, pipeline:read, reports:create, reports:read, vendor:read, workflow:run |
| risk_analyst | agents:read, analytics:query, approvals:decide, approvals:read, dashboard:read, fraud:read, pipeline:read, pipeline:run, reports:create, reports:read, vendor:read, workflow:run |
| auditor | agents:read, approvals:read, audit:read, dashboard:read, pipeline:read, reports:read |
| viewer | agents:read, dashboard:read, fraud:read, pipeline:read, reports:read, vendor:read |

## Endpoints
| method | path | summary | params |
|---|---|---|---|
| GET | `/api/agents` | Agents |  |
| GET | `/api/agents/events` | Events | limit, agent, event_type |
| GET | `/api/agents/workflows` | Workflows | limit |
| POST | `/api/agents/workflows/transaction` | Start Txn Wf |  + JSON body |
| POST | `/api/agents/workflows/vendor` | Start Vendor Wf |  |
| GET | `/api/agents/workflows/{wf}` | Workflow | wf |
| GET | `/api/analytics/examples` | Examples |  |
| GET | `/api/analytics/export/{query_id}` | A Export | query_id, format |
| GET | `/api/analytics/history` | A History |  |
| POST | `/api/analytics/query` | Analytics |  + JSON body |
| GET | `/api/approvals` | Approvals | status |
| POST | `/api/approvals/{approval_id}/decision` | Decide | approval_id + JSON body |
| GET | `/api/audit` | Audit Log | limit |
| GET | `/api/audit/verify` | Audit Verify |  |
| POST | `/api/auth/login` | Login |  + JSON body |
| GET | `/api/auth/me` | Me |  |
| GET | `/api/fraud/model` | Model |  |
| POST | `/api/fraud/score` | Score Event |  + JSON body |
| GET | `/api/fraud/summary` | Fraud Summary |  |
| GET | `/api/fraud/transactions` | Fraud Txns | risk_class, min_prob, category, date_from, date_to, limit, offset, queue_only |
| GET | `/api/fraud/transactions/{txn_id}` | Fraud Txn | txn_id, explain |
| GET | `/api/health` | Health |  |
| GET | `/api/overview` | Overview |  |
| GET | `/api/pipeline/metrics` | Pipeline Metrics |  |
| GET | `/api/pipeline/rejected` | Rejected | run_id, limit |
| GET | `/api/pipeline/runs` | Runs | limit |
| POST | `/api/pipeline/runs` | Start Run |  + JSON body |
| GET | `/api/reports` | Reports |  |
| POST | `/api/reports/{kind}` | Make Report | kind |
| GET | `/api/reports/{rid}` | Report | rid |
| GET | `/api/vendors/anomalies` | V Anom |  |
| GET | `/api/vendors/comparison` | V Cmp | grain, by |
| GET | `/api/vendors/concentration` | V Conc |  |
| GET | `/api/vendors/duplicates` | V Dups |  |
| GET | `/api/vendors/inefficiencies` | V Ineff |  |
| GET | `/api/vendors/performance` | V Perf | limit |
| GET | `/api/vendors/summary` | V Summary |  |
