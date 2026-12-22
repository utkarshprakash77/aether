"""Append-only, hash-chained audit log: hash_i = SHA256(hash_{i-1} || canonical(entry_i)). `verify()` detects edits/deletions."""
from __future__ import annotations
import hashlib, json, threading
from .db import audit_log, get_engine, jdump, utcnow
from sqlalchemy import select, text

_lock = threading.Lock()


def _h(prev: str, ts, actor, role, action, resource, detail) -> str:
    return hashlib.sha256((prev + json.dumps([str(ts), actor, role, action, resource, detail], sort_keys=True)).encode()).hexdigest()


def log(actor: str, role: str | None, action: str, resource: str = "", detail: dict | None = None) -> None:
    d = jdump(detail or {}); ts = utcnow().replace(microsecond=0)
    with _lock, get_engine().begin() as c:
        last = c.execute(text("SELECT hash FROM audit_log ORDER BY id DESC LIMIT 1")).scalar() or "GENESIS"
        c.execute(audit_log.insert().values(ts=ts, actor=actor, role=role, action=action, resource=resource[:200], detail=d, prev_hash=last,
                                            hash=_h(last, ts, actor, role, action, resource[:200], d)))


def verify() -> dict:
    with get_engine().connect() as c:
        rows = c.execute(select(audit_log).order_by(audit_log.c.id)).mappings().all()
    prev = "GENESIS"
    for r in rows:
        if r["prev_hash"] != prev or r["hash"] != _h(prev, r["ts"], r["actor"], r["role"], r["action"], r["resource"], r["detail"]):
            return {"valid": False, "entries": len(rows), "first_bad_id": r["id"]}
        prev = r["hash"]
    return {"valid": True, "entries": len(rows), "head": prev[:16]}
