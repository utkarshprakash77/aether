from __future__ import annotations
import json
from fastapi import APIRouter, Depends, HTTPException, Query, Request
import pandas as pd
from .deps import audit_user
from .. import metrics as M
from ..cache import cache
from ..db import query, jload
from ..masking import mask_row, mask_rows
from ..pipeline.ingest_one import EventIn, ingest_event
from ..security import User, require
from ..vendor import engine as V
from ..ml.scorer import get_scorer

router = APIRouter(prefix="/api", tags=["dashboard"])
R = Depends(require("dashboard:read"))


@router.get("/overview")
def overview(u: User = R): return cache.get_or_set("overview", M.overview, 20)


@router.get("/fraud/summary")
def fraud_summary(u: User = Depends(require("fraud:read"))):
    return cache.get_or_set("fraud_summary", lambda: {"classes": M.class_counts(), "distribution": M.risk_distribution(), "trend": M.fraud_trend(), "heatmap": M.heatmap(), "model": M.model_detail()}, 30)


@router.get("/fraud/model")
def model(u: User = Depends(require("fraud:read"))):
    m = M.model_detail()
    if not m: raise HTTPException(404, "no trained model")
    return m


@router.get("/fraud/transactions")
def fraud_txns(risk_class: str | None = Query(None, pattern="^(LOW|MEDIUM|HIGH|CRITICAL)$"), min_prob: float = Query(0, ge=0, le=1), category: str | None = Query(None, max_length=24),
               date_from: str | None = Query(None, pattern=r"^\d{4}-\d{2}-\d{2}$"), date_to: str | None = Query(None, pattern=r"^\d{4}-\d{2}-\d{2}$"),
               limit: int = Query(50, ge=1, le=200), offset: int = Query(0, ge=0), queue_only: bool = False, u: User = Depends(require("fraud:read"))):
    p = M.transactions_page(risk_class=risk_class, min_prob=min_prob, category=category, date_from=date_from, date_to=date_to, limit=limit, offset=offset, queue_only=queue_only)
    p["rows"] = mask_rows(p["rows"], u); return p


@router.get("/fraud/transactions/{txn_id}")
def fraud_txn(txn_id: str, request: Request, explain: bool = True, u: User = Depends(require("fraud:read"))):
    from ..agents.tools import _features_for
    try: t, f = _features_for(txn_id)
    except LookupError: raise HTTPException(404, "transaction not found")
    sc = get_scorer(); s = sc.score(f).iloc[0].to_dict(); s["indicators"] = json.loads(s["indicators"] or "[]")
    if u.can("pii:view"): audit_user(u, "pii.view", f"transaction:{txn_id}", request=request)
    return {"transaction": mask_row(t, u), "score": s, "shap": sc.explain(f) if explain else [], "features": {k: float(v) for k, v in f.iloc[0].items()},
            "case": (query("SELECT * FROM cases WHERE txn_id=:i", i=txn_id) or [None])[0]}


@router.post("/fraud/score")
def score_event(ev: EventIn, request: Request, u: User = Depends(require("workflow:run"))):
    try: out = ingest_event(ev)
    except LookupError as e: raise HTTPException(404, str(e))
    audit_user(u, "fraud.score_event", out.get("txn_id", "rejected"), {"class": out.get("risk_class")}, request); return out


# ------------------------------------------------------------------ vendors
VR = Depends(require("vendor:read"))
@router.get("/vendors/summary")
def v_summary(u: User = VR): return cache.get_or_set("v_summary", lambda: {"summary": V.summary(), "top": V.top_vendors(10), "categories": V.category_spend(), "monthly": V.monthly().to_dict("records")}, 60)
@router.get("/vendors/concentration")
def v_conc(u: User = VR): return cache.get_or_set("v_conc", V.concentration, 60)
@router.get("/vendors/anomalies")
def v_anom(u: User = VR): return cache.get_or_set("v_anom", lambda: {"invoice_outliers": V.invoice_outliers()[:50], "monthly_spikes": V.anomalies()[:30]}, 60)
@router.get("/vendors/duplicates")
def v_dups(u: User = VR): return cache.get_or_set("v_dups", V.duplicates, 60)
@router.get("/vendors/inefficiencies")
def v_ineff(u: User = VR): return cache.get_or_set("v_ineff", V.inefficiencies, 60)
@router.get("/vendors/performance")
def v_perf(limit: int = Query(25, ge=1, le=300), u: User = VR): return V.performance()[:limit]
@router.get("/vendors/comparison")
def v_cmp(grain: str = Query("quarter", pattern="^(month|quarter)$"), by: str | None = Query(None, pattern="^(department|category)$"), u: User = VR): return V.period_comparison(grain, by)
