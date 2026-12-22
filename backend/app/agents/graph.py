"""LangGraph assembly + workflow lifecycle (start / resume / inspect). Checkpoints are durable (SQLite saver) so pending approvals survive restarts."""
from __future__ import annotations
import sqlite3, uuid, threading
from functools import lru_cache
from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command
from .nodes import WF, decision, fraud, human_gate, plain, reporting, risk, txn_intel, vendor
from ..config import get_settings
from ..db import agent_runs, approvals, get_engine, jdump, jload, query, utcnow
from sqlalchemy import update

_lock = threading.Lock()


def build_graph(checkpointer):
    g = StateGraph(WF)
    for n, f in [("txn_intel", txn_intel), ("fraud", fraud), ("risk", risk), ("vendor", vendor), ("decision", decision), ("human_gate", human_gate), ("reporting", reporting)]: g.add_node(n, f)
    g.add_conditional_edges(START, lambda s: "vendor" if s["kind"] == "vendor" else "txn_intel", {"vendor": "vendor", "txn_intel": "txn_intel"})
    g.add_edge("txn_intel", "fraud"); g.add_edge("fraud", "risk"); g.add_edge("risk", "decision"); g.add_edge("vendor", "decision")
    g.add_edge("decision", "human_gate"); g.add_edge("human_gate", "reporting"); g.add_edge("reporting", END)
    return g.compile(checkpointer=checkpointer)


@lru_cache(maxsize=1)
def get_graph():
    s = get_settings(); path = s.checkpoint_db or str(s.data_dir / "langgraph_checkpoints.db")
    conn = sqlite3.connect(path, check_same_thread=False); return build_graph(SqliteSaver(conn))


def reset_graph(): get_graph.cache_clear()


def _cfg(wf: str): return {"configurable": {"thread_id": wf}}


def _finalize(wf: str):
    snap = get_graph().get_state(_cfg(wf)); vals = plain(snap.values)
    status = "AWAITING_APPROVAL" if snap.next else ("FAILED" if vals.get("failed") else "COMPLETED")
    with get_engine().begin() as c:
        c.execute(update(agent_runs).where(agent_runs.c.workflow_id == wf).values(status=status, result=jdump({k: vals.get(k) for k in ("decision", "report_id", "errors")}),
                                                                                    finished_at=None if status == "AWAITING_APPROVAL" else utcnow()))
    return status


def start_workflow(kind: str, inp: dict, user: str) -> dict:
    assert kind in ("transaction", "vendor")
    wf = ("wf-" if kind == "transaction" else "vr-") + uuid.uuid4().hex[:10]
    with get_engine().begin() as c: c.execute(agent_runs.insert().values(workflow_id=wf, kind=kind, status="RUNNING", input=jdump(inp), created_by=user, started_at=utcnow()))
    get_graph().invoke({"workflow_id": wf, "user": user, "kind": kind, "input": inp, "errors": [], "messages": [], "failed": False}, _cfg(wf))
    return {"workflow_id": wf, "status": _finalize(wf)}


def decide_approval(approval_id: int, status: str, user: str, comment: str | None) -> dict:
    """Records one human decision; when ALL approvals of the workflow are decided, resumes the graph from its checkpoint."""
    row = query("SELECT * FROM approvals WHERE approval_id=:i", i=approval_id)
    if not row: raise KeyError("approval not found")
    a = row[0]
    if a["status"] != "PENDING": raise ValueError(f"approval already {a['status']}")
    with get_engine().begin() as c:
        c.execute(update(approvals).where(approvals.c.approval_id == approval_id).values(status=status, decided_by=user, decided_at=utcnow(), comment=comment))
    wf = a["workflow_id"]; pending = query("SELECT COUNT(*) n FROM approvals WHERE workflow_id=:w AND status='PENDING'", w=wf)[0]["n"]
    if pending: return {"workflow_id": wf, "status": "AWAITING_APPROVAL", "remaining": pending}
    res = {str(r["approval_id"]): {"status": r["status"], "by": r["decided_by"], "comment": r["comment"]} for r in query("SELECT * FROM approvals WHERE workflow_id=:w", w=wf)}
    get_graph().invoke(Command(resume={"resolutions": res}), _cfg(wf))
    return {"workflow_id": wf, "status": _finalize(wf), "remaining": 0}


def workflow_detail(wf: str) -> dict | None:
    r = query("SELECT * FROM agent_runs WHERE workflow_id=:w", w=wf)
    if not r: return None
    snap = get_graph().get_state(_cfg(wf)); vals = plain(snap.values) if snap and snap.values else {}
    return {**r[0], "input": jload(r[0]["input"]), "result": jload(r[0]["result"]), "state": vals, "messages": vals.get("messages", []), "pending_node": list(snap.next) if snap else [],
            "events": query("SELECT * FROM agent_events WHERE workflow_id=:w ORDER BY event_id", w=wf), "approvals": query("SELECT * FROM approvals WHERE workflow_id=:w ORDER BY approval_id", w=wf),
            "checkpoints": [{"seq": c["seq"], "node": c["node"], "ts": c["ts"], "state_keys": sorted((jload(c["state"], {}) or {}).keys())} for c in query("SELECT seq,node,ts,state FROM workflow_checkpoints WHERE workflow_id=:w ORDER BY seq", w=wf)]}
