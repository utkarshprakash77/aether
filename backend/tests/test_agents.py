import pytest
from app.agents import graph as G, tools as T
from app.agents.tools import Ctx, call_tool, ToolPermissionError
from app.db import query, scalar


def _pick(cls):
    return query("SELECT txn_id FROM fraud_scores WHERE risk_class=:c ORDER BY fraud_prob DESC LIMIT 1", c=cls)[0]["txn_id"]


def test_critical_workflow_requires_human_and_resumes(env):
    G.reset_graph(); r = G.start_workflow("transaction", {"txn_id": _pick("CRITICAL")}, "analyst")
    assert r["status"] == "AWAITING_APPROVAL"
    d = G.workflow_detail(r["workflow_id"]); assert d["pending_node"] == ["human_gate"]
    agents_run = [e["agent"] for e in d["events"] if e["event_type"] == "agent_end"]; assert agents_run == ["txn_intel", "fraud", "risk", "decision"]     # real sequence, no reporting yet
    fr = d["state"]["fraud"]; assert {"fraud_probability", "risk_class", "triggered_indicators", "confidence", "uncertainty", "recommended_action", "txn_id"} <= set(fr)
    aid = d["approvals"][0]["approval_id"]; assert d["approvals"][0]["requires_role"] == "sensitive"
    G.reset_graph()                                                                      # simulate process restart: pending approval must still resume
    out = G.decide_approval(aid, "APPROVED", "compliance", "verified with customer")
    assert out["status"] == "COMPLETED"
    d = G.workflow_detail(r["workflow_id"]); assert d["state"]["report_id"] and any(c["node"] == "reporting" for c in d["checkpoints"])
    assert scalar("SELECT status FROM cases WHERE txn_id=:t", t=d["state"]["txn"]["txn_id"]) == "CARD_FROZEN_SIMULATED"
    assert scalar("SELECT COUNT(*) FROM audit_log WHERE action='approval.approved'") >= 1


def test_rejected_approval_is_recorded(env):
    # rejection handling is class-agnostic; use a HIGH txn if the model produced any, else the weakest CRITICAL one (both need approval)
    rows = query("SELECT txn_id FROM fraud_scores WHERE risk_class='HIGH' ORDER BY fraud_prob DESC LIMIT 1") or query("SELECT txn_id FROM fraud_scores WHERE risk_class='CRITICAL' ORDER BY fraud_prob ASC LIMIT 1")
    r = G.start_workflow("transaction", {"txn_id": rows[0]["txn_id"]}, "analyst"); d = G.workflow_detail(r["workflow_id"])
    G.decide_approval(d["approvals"][0]["approval_id"], "REJECTED", "compliance", "false positive")
    assert scalar("SELECT status FROM cases WHERE workflow_id=:w", w=r["workflow_id"]) == "REJECTED_ACTION_REVIEW"


def test_low_risk_completes_without_approval(env):
    r = G.start_workflow("transaction", {"txn_id": _pick("LOW")}, "analyst"); assert r["status"] == "COMPLETED"
    d = G.workflow_detail(r["workflow_id"]); assert d["state"]["decision"]["disposition"] == "AUTO_CLEARED" and not d["approvals"]


def test_agent_permission_boundary(env):
    ctx = Ctx("wf-test")
    with pytest.raises(ToolPermissionError): call_tool(ctx, "fraud", "create_case", {"txn_id": "T000000000000"})
    with pytest.raises(ToolPermissionError): call_tool(ctx, "txn_intel", "score_transaction", {"txn_id": "T000000000000"})
    assert scalar("SELECT COUNT(*) FROM agent_events WHERE workflow_id='wf-test' AND status='denied'") == 2


def test_failure_handling_retries_then_reports(env, monkeypatch):
    calls = {"n": 0}
    def boom(ctx, a): calls["n"] += 1; raise RuntimeError("model service down")
    spec = T.REGISTRY["score_transaction"]; monkeypatch.setattr(spec, "fn", boom)
    r = G.start_workflow("transaction", {"txn_id": _pick("LOW")}, "analyst")
    assert r["status"] == "FAILED" and calls["n"] == 3                                    # 3 attempts
    d = G.workflow_detail(r["workflow_id"]); assert d["state"]["failed"] and not d["state"].get("risk")   # downstream skipped
    assert d["state"]["report_id"]                                                         # reporting still records the failure
    assert sum(e["event_type"] == "retry" for e in d["events"]) == 3


def test_transient_failure_recovers(env, monkeypatch):
    spec = T.REGISTRY["score_transaction"]; orig = spec.fn; seen = {"n": 0}
    def flaky(ctx, a):
        seen["n"] += 1
        if seen["n"] == 1: raise ConnectionError("blip")
        return orig(ctx, a)
    monkeypatch.setattr(spec, "fn", flaky)
    assert G.start_workflow("transaction", {"txn_id": _pick("LOW")}, "analyst")["status"] == "COMPLETED"


def test_vendor_workflow(env):
    r = G.start_workflow("vendor", {}, "analyst"); assert r["status"] == "AWAITING_APPROVAL"
    d = G.workflow_detail(r["workflow_id"]); assert {a["action"] for a in d["approvals"]} >= {"HOLD_PAYMENT_ON_EXACT_DUPLICATE_INVOICES"}
    for a in d["approvals"]: out = G.decide_approval(a["approval_id"], "APPROVED", "compliance", "ok")
    assert out["status"] == "COMPLETED"
    rep = query("SELECT body_md FROM reports WHERE workflow_id=:w", w=r["workflow_id"])[0]["body_md"]; assert "Duplicate invoices" in rep


def test_fraud_narrative_never_contradicts_class(env, monkeypatch):
    from app.agents import llm, nodes
    monkeypatch.setattr(llm, "enabled", lambda: True); monkeypatch.setattr(llm, "complete", lambda *a, **k: "This is LOW risk and fine.")   # contradicts HIGH/CRITICAL
    r = G.start_workflow("transaction", {"txn_id": _pick("CRITICAL")}, "analyst"); d = G.workflow_detail(r["workflow_id"])
    assert d["state"]["fraud"]["narrative_source"] == "template"
