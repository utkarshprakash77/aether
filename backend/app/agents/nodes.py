"""Agent nodes. Each node = (typed input from shared state) -> (tools via registry) -> (Pydantic-validated output + AgentMessage)."""
from __future__ import annotations
import json, time, re
from datetime import datetime, timezone
from operator import add
from typing import Annotated, TypedDict, Callable
import pandas as pd
from langgraph.types import interrupt
from . import llm
from .schemas import (AgentMessage, DecisionOutput, FraudOutput, IntelOutput, Pattern, ProposedAction, RiskOutput)
from .tools import Ctx, ToolPermissionError, call_tool, log_event
from ..db import get_engine, jdump, query, workflow_checkpoints, utcnow
from ..reporting import builders


class WF(TypedDict, total=False):
    workflow_id: str; user: str; kind: str; input: dict
    txn: dict; intel: dict; fraud: dict; risk: dict; vendor: dict; decision: dict; approval: dict; report_id: int
    failed: bool; errors: Annotated[list, add]; messages: Annotated[list, add]


def plain(x):  # JSON-normalise (datetimes etc.) so checkpoints & API responses are always serialisable
    return json.loads(jdump(x))


def msg(sender, recipient, kind, payload) -> dict:
    return AgentMessage(sender=sender, recipient=recipient, kind=kind, payload=plain(payload), ts=datetime.now(timezone.utc).isoformat()).model_dump()


def _checkpoint(wf: str, node: str, state: dict, update: dict):
    merged = plain({**{k: v for k, v in state.items() if k not in ("messages",)}, **{k: v for k, v in update.items() if k not in ("messages",)}})
    with get_engine().begin() as c:
        seq = (c.execute(workflow_checkpoints.select().with_only_columns(workflow_checkpoints.c.id).where(workflow_checkpoints.c.workflow_id == wf)).fetchall())
        c.execute(workflow_checkpoints.insert().values(workflow_id=wf, seq=len(seq) + 1, node=node, state=jdump(merged), ts=utcnow()))


def agent(name: str, retries: int = 3, backoff: float = .05):
    def deco(fn: Callable[[Ctx, dict], dict]):
        def node(state: WF) -> dict:
            wf = state["workflow_id"]
            if state.get("failed") and name != "reporting": return {}
            ctx = Ctx(wf, state.get("user", "system")); log_event(wf, name, "agent_start", inp={"kind": state.get("kind")}); t0 = time.perf_counter(); last = None
            for attempt in range(1, retries + 1):
                try:
                    upd = fn(ctx, state); ms = (time.perf_counter() - t0) * 1000
                    log_event(wf, name, "agent_end", out=f"ok after {attempt} attempt(s)", ms=ms); _checkpoint(wf, name, state, upd); return upd
                except ToolPermissionError as e:                      # permission violations are never retried
                    last = e; break
                except Exception as e:
                    last = e; log_event(wf, name, "retry", out=repr(e), status="error", ms=(time.perf_counter() - t0) * 1000)
                    if attempt < retries: time.sleep(backoff * 2 ** (attempt - 1))
            ms = (time.perf_counter() - t0) * 1000; log_event(wf, name, "agent_end", out=f"FAILED: {last!r}", status="error", ms=ms)
            upd = {"failed": True, "errors": [f"{name}: {last!r}"], "messages": [msg(name, "orchestrator", "failure", {"error": repr(last)})]}
            _checkpoint(wf, name, state, upd); return upd
        node.__name__ = name; return node
    return deco


# ---------------------------------------------------------------- Agent 1
@agent("txn_intel")
def txn_intel(ctx, st):
    t = call_tool(ctx, "txn_intel", "get_transaction", {"txn_id": st["input"]["txn_id"]})
    prof = call_tool(ctx, "txn_intel", "spend_profile", {"customer_id": t["customer_id"], "before_ts": str(t["ts"]), "amount": t["amount"]})
    dups = call_tool(ctx, "txn_intel", "find_duplicate_transactions", {"txn_id": t["txn_id"]})
    pats: list[Pattern] = []; ins: list[str] = []
    if prof["n"] >= 5:
        if t["amount"] > prof["max"] * 1.5: pats.append(Pattern(kind="NEW_MAX_AMOUNT", detail=f"amount {t['amount']:.2f} exceeds the customer's prior maximum {prof['max']:.2f} by >50%", severity="alert"))
        elif t["amount"] > prof["p95"]: pats.append(Pattern(kind="ABOVE_P95", detail=f"amount above customer's 95th percentile ({prof['p95']:.2f})", severity="warn"))
        if t["merchant_category"] not in prof["categories"]: pats.append(Pattern(kind="NEW_CATEGORY", detail=f"first purchase in category '{t['merchant_category']}'", severity="warn"))
        if t["country"] not in prof["countries"]: pats.append(Pattern(kind="NEW_COUNTRY", detail=f"first transaction from {t['country']} (home {t['home_country']})", severity="warn"))
        if prof["channels"].get(t["channel"], 0) / prof["n"] < .05: pats.append(Pattern(kind="RARE_CHANNEL", detail=f"channel '{t['channel']}' used in <5% of history", severity="info"))
    else: ins.append(f"Thin history ({prof['n']} prior transactions): behavioural comparison is low-confidence.")
    if t["hour"] < 5 or t["hour"] >= 23: pats.append(Pattern(kind="NIGHT_TIME", detail=f"transaction at {t['hour']:02d}:00", severity="info"))
    if dups: pats.append(Pattern(kind="POTENTIAL_DUPLICATE", detail=f"{len(dups)} identical transaction(s) within 10 minutes: {[d['txn_id'] for d in dups][:3]}", severity="alert"))
    pct = prof.get("amount_percentile")
    summ = (f"{t['txn_id']}: {t['amount']:.2f} at {t['merchant_category']} via {t['channel']} in {t['country']} ({t['ts']}). "
            + (f"Amount is at the {pct:.0f}th percentile of the customer's {prof['n']} prior transactions (median {prof['median']:.2f})." if prof["n"] else "No prior history."))
    out = IntelOutput(txn_id=t["txn_id"], summary=summ, patterns=pats, duplicates=dups, spend_profile={k: prof.get(k) for k in ("n", "mean", "median", "p95", "max")}, amount_percentile=pct, insights=ins)
    return {"txn": t, "intel": out.model_dump(), "messages": [msg("txn_intel", "fraud", "context", {"patterns": [p.kind for p in pats], "duplicates": len(dups)})]}


# ---------------------------------------------------------------- Agent 2
def _template_narrative(fr: dict) -> str:
    drivers = ", ".join(f"{s['feature']} ({s['shap']:+.2f})" for s in fr["shap_top"][:3]) or "n/a"
    rules = "; ".join(i["rule"] for i in fr["triggered_indicators"]) or "no rule triggered"
    return (f"The model estimates a {fr['fraud_probability']:.1%} fraud probability, which maps to {fr['risk_class']}. Largest contributing factors: {drivers}. "
            f"Rule/anomaly evidence: {rules}. Confidence {fr['confidence']:.2f}; this is a model estimate for analyst review, not a fraud determination.")


@agent("fraud")
def fraud(ctx, st):
    r = call_tool(ctx, "fraud", "score_transaction", {"txn_id": st["txn"]["txn_id"], "explain": True})
    base = dict(txn_id=st["txn"]["txn_id"], fraud_probability=float(r["fraud_prob"]), risk_class=r["risk_class"], triggered_indicators=r["indicators"], confidence=float(r["confidence"]),
                uncertainty=round(1 - float(r["confidence"]), 3), recommended_action=r["recommended_action"], shap_top=r["shap_top"], anomaly_score=float(r["anomaly_score"]),
                model_version=r["model_version"], consistent_with_stored=r["consistent_with_stored"])
    tmpl = _template_narrative(base); text, src = tmpl, "template"
    if llm.enabled():
        facts = json.dumps({k: base[k] for k in ("fraud_probability", "risk_class", "confidence", "triggered_indicators", "shap_top")}, default=str)
        out = llm.complete("You explain a fraud model's output to an analyst. Use ONLY the facts given. Never state or imply the transaction IS fraud; never change the risk class. 3 sentences max.", facts)
        classes = {"LOW", "MEDIUM", "HIGH", "CRITICAL"} - {base["risk_class"]}
        if out and not any(re.search(rf"\b{c}\b", out) for c in classes): text, src = out, "llm"   # guardrail: must not contradict model class
    o = FraudOutput(**base, narrative=text, narrative_source=src)
    return {"fraud": o.model_dump(), "messages": [msg("fraud", "risk", "assessment", {"p": o.fraud_probability, "class": o.risk_class})]}


# ---------------------------------------------------------------- Agent 3
_ORDER = ["LOW", "MEDIUM", "HIGH", "CRITICAL"]

@agent("risk")
def risk(ctx, st):
    t, fr = st["txn"], st["fraud"]
    prof = call_tool(ctx, "risk", "customer_risk_profile", {"customer_id": t["customer_id"], "txn_id": t["txn_id"]})
    cl = call_tool(ctx, "risk", "risk_cluster", {"txn_id": t["txn_id"]}); why = []
    lvl = 0 if prof["alerts_30d"] == 0 and prof["max_prob_30d"] < .3 else 1 if prof["alerts_30d"] < 2 else 2 if prof["alerts_30d"] < 3 else 3
    if prof["alerts_30d"]: why.append(f"{prof['alerts_30d']} prior HIGH/CRITICAL alert(s) for this customer in 30 days")
    lvl = max(lvl, _ORDER.index(fr["risk_class"]) - (1 if fr["risk_class"] == "CRITICAL" else 0))
    ratio = prof["txns_30d"] / prof["txns_prev_30d"] if prof["txns_prev_30d"] else None
    change = {"txns_30d": prof["txns_30d"], "txns_prev_30d": prof["txns_prev_30d"], "ratio": ratio, "activity_surge": bool(ratio and ratio >= 2 and prof["txns_30d"] >= 8)}
    if change["activity_surge"]: why.append(f"activity surge: {prof['txns_30d']} txns vs {prof['txns_prev_30d']} in prior 30d"); lvl = max(lvl, 1)
    if cl["same_device_flagged_24h"]: why.append(f"{cl['same_device_flagged_24h']} other flagged txn(s) on the same device within 24h"); lvl = max(lvl, 2)
    if cl["same_merchant_flagged_24h"] >= 3: why.append(f"{cl['same_merchant_flagged_24h']} flagged txns at this merchant within 24h (possible compromised merchant)"); lvl = max(lvl, 2)
    inv = fr["risk_class"] in ("HIGH", "CRITICAL") or lvl >= 2 or cl["same_device_flagged_24h"] > 0
    o = RiskOutput(customer_id=t["customer_id"], customer_risk_level=_ORDER[min(lvl, 3)], alerts_30d=prof["alerts_30d"], max_prob_30d=prof["max_prob_30d"], cluster=cl, pattern_change=change,
                   investigate=inv, rationale=why or ["no elevated customer-level or cluster risk signals"])
    return {"risk": o.model_dump(), "messages": [msg("risk", "decision", "risk_report", {"level": o.customer_risk_level, "investigate": inv})]}


# ---------------------------------------------------------------- Decision / investigation queue
@agent("decision")
def decision(ctx, st):
    if st["kind"] == "vendor": return _vendor_decision(ctx, st)
    t, fr, rk = st["txn"], st["fraud"], st["risk"]; cls = fr["risk_class"]; acts: list[ProposedAction] = []
    if cls == "CRITICAL":
        pr = "P1"; acts += [ProposedAction(action="HOLD_TRANSACTION_AND_FREEZE_CARD", sensitive=True, requires="sensitive", detail="Block settlement and freeze the card pending customer contact"),
                            ProposedAction(action="OPEN_INVESTIGATION", sensitive=False, detail="Case opened automatically")]
    elif cls == "HIGH":
        pr = "P2"; acts += [ProposedAction(action="ESCALATE_TO_FRAUD_ANALYST", sensitive=True, requires="standard", detail="Escalate for manual review within 4h")]
    elif cls == "MEDIUM":
        pr = "P2" if rk["investigate"] else "P3"; acts.append(ProposedAction(action="STEP_UP_AUTHENTICATION", sensitive=False, detail="Challenge on next activity; keep monitoring"))
        if rk["investigate"]: acts.append(ProposedAction(action="ESCALATE_TO_FRAUD_ANALYST", sensitive=True, requires="standard", detail="Customer/cluster risk elevated"))
    else:
        pr = "P4"; acts.append(ProposedAction(action="AUTO_CLEAR", sensitive=False, detail="No evidence of elevated risk"))
    case_id = None
    if cls != "LOW": case_id = call_tool(ctx, "decision", "create_case", {"txn_id": t["txn_id"], "priority": pr, "status": "OPEN"})["case_id"]
    aids = [call_tool(ctx, "decision", "request_approval", {"action": a.action, "payload": {"txn_id": t["txn_id"], "case_id": case_id, "priority": pr, "detail": a.detail}, "requires": a.requires})["approval_id"]
            for a in acts if a.sensitive]
    disp = "PENDING_APPROVAL" if aids else ("AUTO_CLEARED" if cls == "LOW" else "AUTO_ACTIONED")
    call_tool(ctx, "decision", "write_audit", {"action": "decision.proposed", "resource": t["txn_id"], "detail": {"class": cls, "actions": [a.action for a in acts], "approvals": aids}})
    o = DecisionOutput(disposition=disp, priority=pr, proposed_actions=acts, case_id=case_id, approval_ids=aids)
    return {"decision": o.model_dump(), "messages": [msg("decision", "human" if aids else "reporting", "decision", {"disposition": disp, "approvals": aids})]}


def _vendor_decision(ctx, st):
    v = st["vendor"]; acts: list[ProposedAction] = []; dup = v["duplicates"]
    exact = sum(r["exposure"] for r in dup["exact"])
    if exact > 0: acts.append(ProposedAction(action="HOLD_PAYMENT_ON_EXACT_DUPLICATE_INVOICES", sensitive=True, requires="sensitive", detail=f"{len(dup['exact'])} exact duplicate sets, exposure {exact:,.2f}"))
    if dup["probable"]: acts.append(ProposedAction(action="REVIEW_PROBABLE_DUPLICATES", sensitive=True, requires="standard", detail=f"{len(dup['probable'])} probable duplicates, exposure {sum(r['exposure'] for r in dup['probable']):,.2f}"))
    if v["concentration"]["risk"] != "LOW" or any(c["risk"] == "HIGH" for c in v["concentration"]["by_category"]): acts.append(ProposedAction(action="VENDOR_CONCENTRATION_REVIEW", sensitive=False, detail="Concentration above threshold in ≥1 category"))
    if not acts: acts.append(ProposedAction(action="NO_ACTION", sensitive=False, detail="no issues above thresholds"))
    aids = [call_tool(ctx, "decision", "request_approval", {"action": a.action, "payload": {"detail": a.detail}, "requires": a.requires})["approval_id"] for a in acts if a.sensitive]
    call_tool(ctx, "decision", "write_audit", {"action": "vendor.decision.proposed", "resource": "vendor-review", "detail": {"actions": [a.action for a in acts], "approvals": aids}})
    o = DecisionOutput(disposition="PENDING_APPROVAL" if aids else "AUTO_ACTIONED", priority="P2" if aids else "P4", proposed_actions=acts, approval_ids=aids)
    return {"decision": o.model_dump(), "messages": [msg("decision", "human" if aids else "reporting", "decision", {"approvals": aids})]}


# ---------------------------------------------------------------- Agent 4
@agent("vendor")
def vendor(ctx, st):
    out = {"summary": call_tool(ctx, "vendor", "vendor_summary"), "concentration": call_tool(ctx, "vendor", "vendor_concentration"), "anomalies": call_tool(ctx, "vendor", "vendor_anomalies"),
           "duplicates": call_tool(ctx, "vendor", "vendor_duplicates"), "inefficiencies": call_tool(ctx, "vendor", "vendor_inefficiencies")}
    return {"vendor": plain(out), "messages": [msg("vendor", "decision", "findings", {"dups": len(out["duplicates"]["exact"]) + len(out["duplicates"]["probable"]), "outliers": len(out["anomalies"]["invoice_outliers"])})]}


# ---------------------------------------------------------------- Human approval gate (durable LangGraph interrupt)
def human_gate(state: WF) -> dict:
    ids = (state.get("decision") or {}).get("approval_ids") or []
    if state.get("failed") or not ids: return {}
    # NOTE: no side effects before interrupt(): this node re-executes from the top when resumed.
    resolution = interrupt({"workflow_id": state["workflow_id"], "approval_ids": ids, "waiting_for": "human decision"})
    return {"approval": resolution, "messages": [msg("human", "reporting", "approval_resolution", resolution)]}


# ---------------------------------------------------------------- Agent 6
@agent("reporting")
def reporting(ctx, st):
    ap = st.get("approval") or {}; res = ap.get("resolutions") or {}
    title, body = builders.vendor_review(st) if st["kind"] == "vendor" else builders.fraud_investigation(st)
    rid = call_tool(ctx, "reporting", "save_report", {"kind": "vendor_review" if st["kind"] == "vendor" else "fraud_investigation", "title": title, "body_md": body, "params": {"workflow_id": ctx.workflow_id}})["report_id"]
    case = (st.get("decision") or {}).get("case_id"); txn = (st.get("txn") or {}).get("txn_id", "")
    if st.get("failed"): call_tool(ctx, "reporting", "write_audit", {"action": "workflow.failed", "resource": ctx.workflow_id, "detail": {"errors": st.get("errors")}}); return {"report_id": rid}
    for aid, r in res.items():
        call_tool(ctx, "reporting", "write_audit", {"action": f"approval.{r['status'].lower()}", "resource": f"approval:{aid}", "detail": {"by": r.get("by"), "comment": r.get("comment")}})
    if case:
        stt = "OPEN" if not res else ("REJECTED_ACTION_REVIEW" if any(r["status"] == "REJECTED" for r in res.values()) else
              ("CARD_FROZEN_SIMULATED" if any("FREEZE" in (query("SELECT action FROM approvals WHERE approval_id=:i", i=int(a))[0]["action"]) for a in res) else "ESCALATED"))
        call_tool(ctx, "reporting", "create_case", {"txn_id": txn, "priority": st["decision"]["priority"], "status": stt})
    call_tool(ctx, "reporting", "write_audit", {"action": "workflow.completed", "resource": ctx.workflow_id, "detail": {"report_id": rid, "disposition": (st.get("decision") or {}).get("disposition")}})
    return {"report_id": rid, "messages": [msg("reporting", "end", "report", {"report_id": rid})]}
