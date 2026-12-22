import pytest
from app.analytics import agent as A, tools as AT
from app.agents.tools import Ctx, call_tool, ToolPermissionError
from app.db import scalar, query
import app.analytics.tools  # noqa: ensure registration

QS = {"Which vendors have the highest expenditure?": "top_vendors", "What percentage of transactions are flagged as suspicious?": "flagged_rate",
      "Which transaction categories show unusual growth?": "category_growth", "Identify vendors with abnormal spending patterns": "analyze_vendor_anomalies",
      "Summarize fraud trends over the last quarter": "fraud_trend", "Compare monthly spending across departments": "department_monthly",
      "show me the top 5 vendors": "top_vendors", "any duplicate invoices?": "duplicate_invoices", "vendor concentration risk": "analyze_vendor_concentration"}

@pytest.mark.parametrize("q,tool", QS.items())
def test_planner_maps_questions(q, tool): assert A.rule_plan(q).tool == tool

def test_end_to_end_answers_are_evidence_backed(env):
    for q in QS:
        r = A.answer(q, "analyst"); assert r["supported"], q
        res = r["result"]; assert res["rows"] and res["citations"] and res["citations"][0]["source"] and res["chart"]
        assert A.grounded(r["narrative"], A.AT.ToolResult(**res)), (q, r["narrative"])

def test_numbers_match_database(env):
    r = A.answer("What percentage of transactions are flagged as suspicious?", "analyst")["result"]["metrics"]
    n = scalar("SELECT COUNT(*) FROM transactions"); f = scalar("SELECT COUNT(*) FROM fraud_scores WHERE risk_class IN ('HIGH','CRITICAL')")
    assert r["transactions"] == n and r["flagged"] == f and abs(r["flagged_pct"] - 100 * f / n) < 1e-9
    top = A.answer("top 3 vendors", "analyst")["result"]["rows"]
    assert top[0]["spend"] == scalar("SELECT MAX(s) FROM (SELECT SUM(amount) s FROM invoices GROUP BY vendor_id) x") and len(top) == 3

def test_top_n_parsing(env): assert A.rule_plan("top ten vendors by spend").args["n"] == 10 and A.rule_plan("top 5 vendors").args["n"] == 5

def test_unsupported_and_injection_never_executes_sql(env):
    r = A.answer("DROP TABLE transactions; SELECT * FROM users", "analyst"); assert r["supported"] is False
    assert scalar("SELECT COUNT(*) FROM transactions") > 0 and scalar("SELECT COUNT(*) FROM users") >= 0

def test_tool_args_validated(env):
    with pytest.raises(Exception): call_tool(Ctx("q-x"), "analytics", "top_vendors", {"n": 9999})
    with pytest.raises(ToolPermissionError): call_tool(Ctx("q-x"), "fraud", "top_vendors", {})

def test_llm_plan_rejected_when_invalid(env, monkeypatch):
    monkeypatch.setattr(A.llm, "enabled", lambda: True); monkeypatch.setattr(A.llm, "complete_json", lambda *a, **k: {"tool": "run_sql", "args": {"sql": "DROP TABLE x"}})
    plan, src = A.make_plan("top vendors"); assert src == "rules" and plan.tool == "top_vendors"

def test_llm_narrative_with_invented_numbers_is_discarded(env, monkeypatch):
    monkeypatch.setattr(A.llm, "enabled", lambda: True); monkeypatch.setattr(A.llm, "complete_json", lambda *a, **k: None)
    monkeypatch.setattr(A.llm, "complete", lambda *a, **k: "Spend is $987,654,321 and rose 77.7%.")
    r = A.answer("top vendors", "analyst"); assert r["narrative_source"] == "template"

def test_period_resolution():
    assert AT.resolve(AT.Period(kind="last_quarter"), "2026-06")[:2] == ("2026-04", "2026-06")
    assert AT.resolve(AT.Period(kind="last_quarter"), "2026-05")[:2] == ("2026-01", "2026-03")
    assert AT.resolve(AT.Period(kind="last_n_months", n=3), "2026-02")[:2] == ("2025-12", "2026-02")


def test_refusal_is_not_counted_as_agent_failure(env):
    from app.agents import registry
    before = next(a for a in registry.status() if a["id"] == "analytics")["failures"]
    A.answer("DROP TABLE users", "analyst"); A.answer("what is the meaning of life", "analyst")
    after = next(a for a in registry.status() if a["id"] == "analytics")["failures"]; assert after == before
