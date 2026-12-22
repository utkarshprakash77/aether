"""The six agents + orchestrator stage, with live status derived from agent_events (nothing hardcoded)."""
from __future__ import annotations
from .tools import REGISTRY
from ..db import query
import app.analytics.tools  # noqa: F401  (registers analytics tools)

AGENTS = [
    ("txn_intel", "Transaction Intelligence Agent", "Analyses transaction patterns, abnormal spend, duplicates; produces context summaries."),
    ("fraud", "Fraud Detection Agent", "Hybrid rules + XGBoost + anomaly scoring with SHAP explanations. Decisions come from model output only."),
    ("risk", "Risk Intelligence Agent", "Customer/cluster risk, pattern-change detection, investigation recommendation."),
    ("vendor", "Vendor Spend Intelligence Agent", "Vendor spend, duplicates, anomalies, concentration, procurement inefficiency."),
    ("analytics", "LLM Analytics Agent", "Natural-language → validated analytical tool calls → evidence-backed answers."),
    ("reporting", "Reporting & Compliance Agent", "Reports, audit trail, approvals/escalation tracking."),
    ("decision", "Decision / Investigation Queue", "Orchestrator stage: maps evidence to proposed actions, opens cases, requests human approval."),
]


def status() -> list[dict]:
    stats = {r["agent"]: r for r in query("""SELECT agent, SUM(CASE WHEN event_type='agent_end' THEN 1 ELSE 0 END) runs, SUM(CASE WHEN event_type='agent_end' AND status='error' THEN 1 ELSE 0 END) failures,
                                              SUM(CASE WHEN event_type='retry' THEN 1 ELSE 0 END) retries, SUM(CASE WHEN event_type='tool_call' THEN 1 ELSE 0 END) tool_calls,
                                              SUM(CASE WHEN status='denied' THEN 1 ELSE 0 END) denied, AVG(CASE WHEN event_type='agent_end' THEN duration_ms END) avg_ms, MAX(ts) last_active
                                       FROM agent_events GROUP BY agent""")}
    out = []
    for aid, name, desc in AGENTS:
        s = stats.get(aid, {}); runs = s.get("runs") or 0; fails = s.get("failures") or 0
        out.append({"id": aid, "name": name, "description": desc, "tools": sorted(t.name for t in REGISTRY.values() if aid in t.agents), "runs": runs, "failures": fails, "retries": s.get("retries") or 0,
                    "tool_calls": s.get("tool_calls") or 0, "permission_denials": s.get("denied") or 0, "avg_ms": s.get("avg_ms"), "last_active": s.get("last_active"),
                    "state": "IDLE" if not runs else ("DEGRADED" if fails / max(runs, 1) > .1 else "HEALTHY")})
    return out
