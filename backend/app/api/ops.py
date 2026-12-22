from __future__ import annotations
import csv, io, threading
from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, Request
from fastapi.responses import PlainTextResponse, JSONResponse
from pydantic import BaseModel, Field
from typing import Literal
from .deps import audit_user
from .. import audit, metrics as M
from ..agents import graph as G, registry
from ..analytics import agent as A
from ..config import get_settings
from ..db import jload, query, scalar
from ..pipeline.batch import run_batch
from ..pipeline.stream import run_stream
from ..reporting import builders
from ..security import User, require
from ..tools_reports import create_report

router = APIRouter(prefix="/api", tags=["operations"])
_pipe_lock = threading.Lock()


# --------------------------------------------------------------- pipeline
@router.get("/pipeline/runs")
def runs(limit: int = Query(30, ge=1, le=200), u: User = Depends(require("pipeline:read"))):
    rows = query("SELECT * FROM pipeline_runs ORDER BY started_at DESC LIMIT :l", l=limit)
    for r in rows:
        for k in ("checkpoint", "stage_timings", "quality"): r[k] = jload(r[k])
    return rows


@router.get("/pipeline/metrics")
def pipeline_metrics(u: User = Depends(require("pipeline:read"))):
    t = query("SELECT COALESCE(SUM(rows_in),0) rows_in, COALESCE(SUM(rows_valid),0) valid, COALESCE(SUM(rows_rejected),0) rejected, COALESCE(SUM(rows_duplicates),0) dups, COALESCE(SUM(rows_scored),0) scored, COUNT(*) runs, COALESCE(SUM(retries),0) retries FROM pipeline_runs")[0]
    by = query("SELECT run_id, kind, status, started_at, throughput_rps, latency_ms_p50, latency_ms_p95, rows_in, rows_rejected FROM pipeline_runs ORDER BY started_at")
    last = query("SELECT stage_timings FROM pipeline_runs WHERE kind='batch' AND status='SUCCEEDED' ORDER BY started_at DESC LIMIT 1")
    return {"totals": t, "history": by, "health": M.pipeline_health(), "last_batch_stage_seconds": jload(last[0]["stage_timings"], {}) if last else {},
            "rejects_by_reason": query("SELECT reason, COUNT(*) n FROM rejected_records GROUP BY reason ORDER BY n DESC")}


class RunReq(BaseModel): mode: Literal["batch", "stream"] = "stream"; events: int = Field(5000, ge=100, le=100_000); resume_run_id: str | None = Field(None, max_length=40)


@router.post("/pipeline/runs", status_code=202)
def start_run(req: RunReq, bg: BackgroundTasks, request: Request, u: User = Depends(require("pipeline:run"))):
    if not _pipe_lock.acquire(blocking=False): raise HTTPException(409, "a pipeline run is already in progress")
    def job():
        try: run_batch(get_settings().synth_dir, resume_run_id=req.resume_run_id) if req.mode == "batch" else run_stream(req.events)
        finally: _pipe_lock.release()
    bg.add_task(job); audit_user(u, "pipeline.start", req.mode, req.model_dump(), request); return {"accepted": True, "mode": req.mode}


@router.get("/pipeline/rejected")
def rejected(run_id: str | None = None, limit: int = Query(50, le=500), u: User = Depends(require("pipeline:read"))):
    return query("SELECT * FROM rejected_records WHERE (:r IS NULL OR run_id=:r) ORDER BY id DESC LIMIT :l", r=run_id, l=limit)


# --------------------------------------------------------------- agents / workflows / approvals
AR = Depends(require("agents:read"))
@router.get("/agents")
def agents(u: User = AR): return registry.status()


@router.get("/agents/workflows")
def workflows(limit: int = Query(30, le=200), u: User = AR):
    rows = query("SELECT workflow_id, kind, status, created_by, started_at, finished_at, input FROM agent_runs ORDER BY started_at DESC LIMIT :l", l=limit)
    for r in rows: r["input"] = jload(r["input"])
    return rows


@router.get("/agents/workflows/{wf}")
def workflow(wf: str, u: User = AR):
    d = G.workflow_detail(wf)
    if not d: raise HTTPException(404, "workflow not found")
    return d


class TxnWf(BaseModel): txn_id: str = Field(pattern=r"^[A-Za-z0-9_-]{3,24}$")


@router.post("/agents/workflows/transaction")
def start_txn_wf(b: TxnWf, request: Request, u: User = Depends(require("workflow:run"))):
    if not query("SELECT 1 FROM fraud_scores WHERE txn_id=:i", i=b.txn_id): raise HTTPException(404, "transaction not found or not scored")
    r = G.start_workflow("transaction", {"txn_id": b.txn_id}, u.username); audit_user(u, "workflow.start", r["workflow_id"], {"kind": "transaction", "txn_id": b.txn_id}, request); return r


@router.post("/agents/workflows/vendor")
def start_vendor_wf(request: Request, u: User = Depends(require("workflow:run"))):
    r = G.start_workflow("vendor", {}, u.username); audit_user(u, "workflow.start", r["workflow_id"], {"kind": "vendor"}, request); return r


@router.get("/agents/events")
def events(limit: int = Query(100, le=500), agent: str | None = Query(None, max_length=40), event_type: str | None = Query(None, max_length=16), u: User = AR):
    return query("SELECT * FROM agent_events WHERE (:a IS NULL OR agent=:a) AND (:e IS NULL OR event_type=:e) ORDER BY event_id DESC LIMIT :l", a=agent, e=event_type, l=limit)


@router.get("/approvals")
def approvals(status: str | None = Query(None, pattern="^(PENDING|APPROVED|REJECTED)$"), u: User = Depends(require("approvals:read"))):
    rows = query("SELECT * FROM approvals WHERE (:s IS NULL OR status=:s) ORDER BY approval_id DESC LIMIT 200", s=status)
    for r in rows: r["payload"] = jload(r["payload"]); r["can_decide"] = u.can("approvals:decide_sensitive" if r["requires_role"] == "sensitive" else "approvals:decide") and r["status"] == "PENDING"
    return rows


class Decision(BaseModel): status: Literal["APPROVED", "REJECTED"]; comment: str | None = Field(None, max_length=500)


@router.post("/approvals/{approval_id}/decision")
def decide(approval_id: int, d: Decision, request: Request, u: User = Depends(require("approvals:decide"))):
    row = query("SELECT a.*, r.created_by initiator FROM approvals a JOIN agent_runs r ON r.workflow_id=a.workflow_id WHERE a.approval_id=:i", i=approval_id)
    if not row: raise HTTPException(404, "approval not found")
    a = row[0]
    if a["requires_role"] == "sensitive" and not u.can("approvals:decide_sensitive"): raise HTTPException(403, "sensitive actions require compliance officer or admin")
    if a["requires_role"] == "sensitive" and a["initiator"] == u.username: raise HTTPException(403, "separation of duties: initiator cannot approve a sensitive action")
    try: out = G.decide_approval(approval_id, d.status, u.username, d.comment)
    except ValueError as e: raise HTTPException(409, str(e))
    audit_user(u, f"approval.{d.status.lower()}.request", f"approval:{approval_id}", {"comment": d.comment, "workflow": a["workflow_id"]}, request); return out


# --------------------------------------------------------------- analytics
class Q(BaseModel): question: str = Field(min_length=3, max_length=500)


@router.post("/analytics/query")
def analytics(q: Q, request: Request, u: User = Depends(require("analytics:query"))):
    r = A.answer(q.question, u.username); audit_user(u, "analytics.query", r["query_id"], {"question": q.question[:200], "supported": r["supported"]}, request); return r


@router.get("/analytics/examples")
def examples(u: User = Depends(require("analytics:query"))): return A.EXAMPLES


@router.get("/analytics/history")
def a_history(u: User = Depends(require("analytics:query"))):
    return query("SELECT query_id, username, question, planner, duration_ms, created_at FROM analytics_queries ORDER BY created_at DESC LIMIT 50")


@router.get("/analytics/export/{query_id}")
def a_export(query_id: str, request: Request, format: Literal["csv", "md", "json"] = "csv", u: User = Depends(require("analytics:query"))):
    r = query("SELECT result FROM analytics_queries WHERE query_id=:q", q=query_id)
    if not r: raise HTTPException(404, "query not found")
    p = jload(r[0]["result"]); res = p["result"]; audit_user(u, "analytics.export", query_id, {"format": format}, request)
    if format == "json": return JSONResponse(p)
    if format == "csv":
        b = io.StringIO(); w = csv.DictWriter(b, fieldnames=res["columns"], extrasaction="ignore"); w.writeheader(); [w.writerow({k: ("" if v is None else v) for k, v in row.items()}) for row in res["rows"]]
        return PlainTextResponse(b.getvalue(), media_type="text/csv", headers={"Content-Disposition": f"attachment; filename={query_id}.csv"})
    md = [f"# {res['title']}", f"*Question:* {p['question']}", f"*Period:* {res['period']}", "", p["narrative"], "", "## Evidence"]
    md += [f"- **{c['source']}** — {c['aggregation']} · filters {c['filters']} · {c['rows_aggregated']} records · sample ids {c['sample_record_ids']}" for c in res["citations"]]
    if res["columns"]: md += ["", "| " + " | ".join(res["columns"]) + " |", "|" + "---|" * len(res["columns"])] + ["| " + " | ".join(str(r.get(c, "")) for c in res["columns"]) + " |" for r in res["rows"][:50]]
    return PlainTextResponse("\n".join(md), media_type="text/markdown", headers={"Content-Disposition": f"attachment; filename={query_id}.md"})


# --------------------------------------------------------------- reports & audit
@router.get("/reports")
def reports(u: User = Depends(require("reports:read"))):
    return query("SELECT report_id, kind, title, created_by, created_at, workflow_id FROM reports ORDER BY report_id DESC LIMIT 100")


@router.get("/reports/{rid}")
def report(rid: int, u: User = Depends(require("reports:read"))):
    r = query("SELECT * FROM reports WHERE report_id=:i", i=rid)
    if not r: raise HTTPException(404, "report not found")
    return r[0]


@router.post("/reports/{kind}")
def make_report(kind: Literal["executive", "vendor"], request: Request, u: User = Depends(require("reports:create"))):
    rid = create_report(kind, u.username); audit_user(u, "report.create", f"report:{rid}", {"kind": kind}, request); return {"report_id": rid}


@router.get("/audit")
def audit_log(limit: int = Query(100, le=500), u: User = Depends(require("audit:read"))):
    return query("SELECT id, ts, actor, role, action, resource, detail, hash FROM audit_log ORDER BY id DESC LIMIT :l", l=limit)


@router.get("/audit/verify")
def audit_verify(u: User = Depends(require("audit:read"))): return audit.verify()
