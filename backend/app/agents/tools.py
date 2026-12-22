"""Permissioned tool registry. Agents never touch the DB directly: they call `call_tool(ctx, agent, name, args)`, which
1) enforces the per-agent allow-list (agent permission boundary), 2) validates args with Pydantic, 3) times + logs the invocation."""
from __future__ import annotations
import time, json
from dataclasses import dataclass
from typing import Any, Callable
import numpy as np, pandas as pd
from pydantic import BaseModel, Field
from ..db import agent_events, cases, get_engine, jdump, jload, query, scalar, utcnow, approvals, reports
from ..ml.features import batch_features
from ..ml.scorer import get_scorer
from ..vendor import engine as V


class ToolPermissionError(PermissionError): ...


@dataclass
class Ctx:
    workflow_id: str; user: str = "system"


@dataclass
class ToolSpec:
    name: str; fn: Callable[[Ctx, BaseModel], Any]; args: type[BaseModel]; agents: frozenset[str]; sensitive: bool; doc: str


REGISTRY: dict[str, ToolSpec] = {}


def tool(name: str, args: type[BaseModel], agents: list[str], sensitive: bool = False):
    def deco(fn):
        if name in REGISTRY: raise RuntimeError(f"duplicate tool name: {name}")
        REGISTRY[name] = ToolSpec(name, fn, args, frozenset(agents), sensitive, (fn.__doc__ or "").strip()); return fn
    return deco


def log_event(workflow_id, agent, event_type, tool_name=None, inp=None, out=None, status="ok", ms=None):
    with get_engine().begin() as c:
        c.execute(agent_events.insert().values(workflow_id=workflow_id, agent=agent, event_type=event_type, tool=tool_name, input=jdump(inp)[:4000] if inp is not None else None,
                                               output_summary=(str(out)[:600] if out is not None else None), status=status, duration_ms=ms, ts=utcnow()))


def call_tool(ctx: Ctx, agent: str, name: str, args: dict | None = None):
    spec = REGISTRY.get(name)
    if spec is None: raise KeyError(f"unknown tool {name}")
    if agent not in spec.agents:
        log_event(ctx.workflow_id, agent, "tool_call", name, args, "DENIED: agent not permitted", "denied", 0)
        raise ToolPermissionError(f"agent '{agent}' may not call tool '{name}'")
    t = time.perf_counter()
    try:
        parsed = spec.args(**(args or {})); out = spec.fn(ctx, parsed)
        log_event(ctx.workflow_id, agent, "tool_call", name, parsed.model_dump(), _brief(out), "ok", (time.perf_counter() - t) * 1000); return out
    except Exception as e:
        log_event(ctx.workflow_id, agent, "tool_call", name, args, repr(e), "error", (time.perf_counter() - t) * 1000); raise


def _brief(o) -> str:
    if isinstance(o, dict): return "{" + ", ".join(f"{k}: {str(v)[:40]}" for k, v in list(o.items())[:6]) + "}"
    return f"{type(o).__name__}[{len(o)}]" if hasattr(o, "__len__") else str(o)[:200]


class TxnArgs(BaseModel): txn_id: str = Field(min_length=3, max_length=24, pattern=r"^[A-Za-z0-9_-]+$")
class CustArgs(BaseModel): customer_id: int; before_ts: str | None = None; limit: int = Field(200, le=1000); amount: float | None = None
class NoArgs(BaseModel): pass


def _txn(txn_id):
    r = query("SELECT t.*, c.home_country, c.account_age_days, c.credit_limit, c.segment FROM transactions t JOIN customers c ON c.customer_id=t.customer_id WHERE t.txn_id=:i", i=txn_id)
    if not r: raise LookupError(f"transaction {txn_id} not found")
    return r[0]


@tool("get_transaction", TxnArgs, ["txn_intel", "fraud", "risk", "reporting", "decision"])
def t_get_txn(ctx, a: TxnArgs): 
    """Fetch one transaction with customer attributes."""
    return _txn(a.txn_id)


@tool("spend_profile", CustArgs, ["txn_intel"])
def t_spend_profile(ctx, a: CustArgs):
    """Customer spend statistics from transactions strictly before the given timestamp."""
    before = a.before_ts or "9999-12-31"
    rows = query("SELECT amount, merchant_category, country, channel FROM transactions WHERE customer_id=:c AND ts<:b ORDER BY ts DESC LIMIT :l", c=a.customer_id, b=before, l=a.limit)
    if not rows: return {"n": 0}
    df = pd.DataFrame(rows)
    out = {"n": len(df), "mean": float(df.amount.mean()), "median": float(df.amount.median()), "p95": float(df.amount.quantile(.95)), "max": float(df.amount.max()),
           "categories": df.merchant_category.value_counts().to_dict(), "countries": df.country.value_counts().to_dict(), "channels": df.channel.value_counts().to_dict()}
    if a.amount is not None: out["amount_percentile"] = float((df.amount < a.amount).mean() * 100)
    return out


@tool("find_duplicate_transactions", TxnArgs, ["txn_intel"])
def t_dups(ctx, a: TxnArgs):
    """Same customer + merchant + amount within 10 minutes of the transaction (potential duplicate/replay)."""
    t = _txn(a.txn_id)
    rows = query("SELECT txn_id, ts FROM transactions WHERE customer_id=:c AND merchant_id=:m AND amount=:a AND txn_id<>:i", c=t["customer_id"], m=t["merchant_id"], a=t["amount"], i=t["txn_id"])
    ts = pd.Timestamp(t["ts"]); return [r for r in rows if abs((pd.Timestamp(r["ts"]) - ts).total_seconds()) <= 600]


def _features_for(txn_id: str) -> tuple[dict, pd.DataFrame]:
    """Builds the feature row for `txn_id` from the customer's full history (<= that txn) using the SAME batch code as training."""
    t = _txn(txn_id)
    hist = pd.DataFrame(query("""SELECT t.txn_id, t.customer_id, t.ts, t.amount, t.merchant_category, t.country, t.channel, t.device_id, t.device_rooted, c.home_country, c.account_age_days, c.credit_limit
                                 FROM transactions t JOIN customers c ON c.customer_id=t.customer_id WHERE t.customer_id=:c AND t.ts<=:ts ORDER BY t.ts""", c=t["customer_id"], ts=t["ts"]))
    hist["ts"] = pd.to_datetime(hist["ts"]); f = batch_features(hist)
    pos = hist.index[hist.txn_id == txn_id][-1]; return t, f.loc[[pos]]


class ScoreArgs(BaseModel): txn_id: str = Field(pattern=r"^[A-Za-z0-9_-]+$", max_length=24); explain: bool = True


@tool("score_transaction", ScoreArgs, ["fraud"])
def t_score(ctx, a: ScoreArgs):
    """Run the fraud model on a transaction (features rebuilt from DB history), optionally with SHAP explanation."""
    sc = get_scorer()
    if sc is None: raise RuntimeError("no active fraud model")
    t, f = _features_for(a.txn_id); out = sc.score(f).iloc[0].to_dict()
    stored = query("SELECT fraud_prob, risk_class FROM fraud_scores WHERE txn_id=:i", i=a.txn_id)
    out["consistent_with_stored"] = bool(stored and stored[0]["risk_class"] == out["risk_class"] and abs(stored[0]["fraud_prob"] - out["fraud_prob"]) < .02)
    out["indicators"] = json.loads(out.get("indicators") or "[]")
    out["shap_top"] = sc.explain(f) if a.explain else []; out["features"] = {k: float(v) for k, v in f.iloc[0].items()}; return out


class RiskArgs(BaseModel): customer_id: int; txn_id: str = Field(pattern=r"^[A-Za-z0-9_-]+$", max_length=24)


@tool("customer_risk_profile", RiskArgs, ["risk"])
def t_cust_risk(ctx, a: RiskArgs):
    """Alert history of the customer in the 30 days before the transaction + transaction-rate change vs prior 30 days."""
    t = _txn(a.txn_id); ts = pd.Timestamp(t["ts"])
    r = query("""SELECT COUNT(*) n, COALESCE(MAX(s.fraud_prob),0) mx, SUM(CASE WHEN s.risk_class IN ('HIGH','CRITICAL') THEN 1 ELSE 0 END) alerts
                 FROM transactions t JOIN fraud_scores s ON s.txn_id=t.txn_id WHERE t.customer_id=:c AND t.ts>=:a AND t.ts<:b""", c=a.customer_id, a=str(ts - pd.Timedelta(days=30)), b=str(ts))[0]
    prev = scalar("SELECT COUNT(*) FROM transactions WHERE customer_id=:c AND ts>=:a AND ts<:b", c=a.customer_id, a=str(ts - pd.Timedelta(days=60)), b=str(ts - pd.Timedelta(days=30)))
    return {"txns_30d": r["n"], "alerts_30d": int(r["alerts"] or 0), "max_prob_30d": float(r["mx"] or 0), "txns_prev_30d": prev}


@tool("risk_cluster", TxnArgs, ["risk"])
def t_cluster(ctx, a: TxnArgs):
    """Other flagged transactions within ±24h sharing the device or merchant (ring / compromised-merchant signal)."""
    t = _txn(a.txn_id); ts = pd.Timestamp(t["ts"]); p = dict(a=str(ts - pd.Timedelta(hours=24)), b=str(ts + pd.Timedelta(hours=24)), i=a.txn_id)
    base = "FROM transactions t JOIN fraud_scores s ON s.txn_id=t.txn_id WHERE t.ts>=:a AND t.ts<=:b AND t.txn_id<>:i AND s.risk_class IN ('HIGH','CRITICAL')"
    dev = scalar(f"SELECT COUNT(*) {base} AND t.device_id=:d", d=t["device_id"], **p); mer = scalar(f"SELECT COUNT(*) {base} AND t.merchant_id=:m", m=t["merchant_id"], **p)
    cu = scalar(f"SELECT COUNT(*) {base} AND t.customer_id=:c", c=t["customer_id"], **p)
    return {"same_device_flagged_24h": dev, "same_merchant_flagged_24h": mer, "same_customer_flagged_24h": cu}


class CaseArgs(BaseModel): txn_id: str = Field(pattern=r"^[A-Za-z0-9_-]+$", max_length=24); priority: str = "P3"; status: str = "OPEN"


@tool("create_case", CaseArgs, ["decision", "reporting"])
def t_case(ctx, a: CaseArgs):
    """Open (or update) an investigation case for a transaction."""
    now = utcnow(); ex = query("SELECT case_id FROM cases WHERE txn_id=:i", i=a.txn_id)
    with get_engine().begin() as c:
        if ex:
            c.execute(cases.update().where(cases.c.case_id == ex[0]["case_id"]).values(status=a.status, priority=a.priority, workflow_id=ctx.workflow_id, updated_at=now)); return {"case_id": ex[0]["case_id"]}
        r = c.execute(cases.insert().values(txn_id=a.txn_id, status=a.status, priority=a.priority, workflow_id=ctx.workflow_id, created_at=now, updated_at=now)); return {"case_id": int(r.inserted_primary_key[0])}


class ApprovalArgs(BaseModel): action: str; payload: dict = {}; requires: str = "standard"


@tool("request_approval", ApprovalArgs, ["decision"], sensitive=True)
def t_approval(ctx, a: ApprovalArgs):
    """Create a human-approval request for a sensitive action (blocks execution until decided)."""
    with get_engine().begin() as c:
        r = c.execute(approvals.insert().values(workflow_id=ctx.workflow_id, action=a.action, payload=jdump(a.payload), status="PENDING", requires_role=a.requires, requested_by=ctx.user, requested_at=utcnow()))
        return {"approval_id": int(r.inserted_primary_key[0])}


class ReportArgs(BaseModel): kind: str; title: str; body_md: str; params: dict = {}


@tool("save_report", ReportArgs, ["reporting"])
def t_report(ctx, a: ReportArgs):
    """Persist a generated report."""
    with get_engine().begin() as c:
        r = c.execute(reports.insert().values(kind=a.kind, title=a.title, body_md=a.body_md, params=jdump(a.params), created_by=ctx.user, created_at=utcnow(), workflow_id=ctx.workflow_id)); return {"report_id": int(r.inserted_primary_key[0])}


@tool("vendor_anomalies", NoArgs, ["vendor"])
def t_v_anom(ctx, a): 
    """Invoice-level and vendor-month spend anomalies."""
    return {"invoice_outliers": V.invoice_outliers()[:25], "monthly_spikes": V.anomalies()[:15]}

@tool("vendor_duplicates", NoArgs, ["vendor"])
def t_v_dup(ctx, a):
    """Exact and probable duplicate invoices."""
    return V.duplicates()

@tool("vendor_inefficiencies", NoArgs, ["vendor"])
def t_v_ineff(ctx, a):
    """Maverick spend, tail fragmentation, late payments."""
    return V.inefficiencies()

@tool("vendor_concentration", NoArgs, ["vendor"])
def t_v_conc(ctx, a):
    """HHI and top-N concentration overall and per category."""
    return V.concentration()

@tool("vendor_summary", NoArgs, ["vendor", "reporting"])
def t_v_sum(ctx, a):
    """Total spend, vendors, top vendors."""
    return {"summary": V.summary(), "top": V.top_vendors(10), "categories": V.category_spend()}


class AuditArgs(BaseModel): action: str; resource: str = ""; detail: dict = {}


@tool("write_audit", AuditArgs, ["reporting", "decision"])
def t_audit(ctx, a: AuditArgs):
    """Append an entry to the tamper-evident audit log."""
    from .. import audit
    audit.log(f"agent-workflow:{ctx.workflow_id}", "agent", a.action, a.resource, {**a.detail, "initiated_by": ctx.user}); return {"ok": True}
