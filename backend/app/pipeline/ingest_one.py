"""Single-event ingestion for the REST API: validate -> store -> causal features from DB history -> score -> store score."""
from __future__ import annotations
import uuid
import pandas as pd
from pydantic import BaseModel, Field
from typing import Literal
from .validate import validate_and_clean
from .batch import store_chunk
from ..data.generator import CATEGORIES, CHANNELS
from ..db import get_engine, query
from ..ml.scorer import get_scorer
from ..cache import cache


class EventIn(BaseModel):
    customer_id: int; ts: str; amount: float = Field(gt=0, le=1_000_000); merchant_id: str = Field(max_length=12, pattern=r"^[A-Za-z0-9]+$")
    merchant_category: Literal[tuple(CATEGORIES)]; country: str = Field(min_length=2, max_length=2); channel: Literal[tuple(CHANNELS)]
    device_id: int; device_rooted: int = Field(0, ge=0, le=1)


def ingest_event(ev: EventIn) -> dict:
    cust = pd.read_sql("SELECT * FROM customers WHERE customer_id=%d" % ev.customer_id, get_engine())
    if cust.empty: raise LookupError("unknown customer")
    c = cust.iloc[0]; txn_id = "A" + uuid.uuid4().hex[:11].upper()
    raw = pd.DataFrame([{**ev.model_dump(), "txn_id": txn_id, "account_number": c["account_number"], "card_last4": c["card_last4"], "label": 0, "ts": pd.Timestamp(ev.ts)}])
    clean, rep = validate_and_clean(raw, cust)
    if clean.empty: return {"accepted": False, "reasons": rep["reject_reasons"]}
    with get_engine().begin() as conn: store_chunk(conn, clean, None)
    from ..agents.tools import _features_for
    _, f = _features_for(txn_id); sc = get_scorer().score(f)
    with get_engine().begin() as conn:
        s = sc.copy(); s.insert(0, "txn_id", txn_id)
        from ..db import fraud_scores, insert_ignore, utcnow
        s["scored_at"] = utcnow(); s["indicators"] = s["indicators"].replace("", None); insert_ignore(conn, fraud_scores, s.to_dict("records"))
    r = sc.iloc[0].to_dict(); from .. import rollup; t_ = pd.Timestamp(ev.ts); rollup.add_event(t_.strftime('%Y-%m-%d'), t_.strftime('%Y-%m'), t_.hour, ev.merchant_category, r['risk_class'], ev.amount, float(r['fraud_prob'])); cache.bump()
    return {"accepted": True, "txn_id": txn_id, "fraud_probability": r["fraud_prob"], "risk_class": r["risk_class"], "confidence": r["confidence"], "uncertainty": round(1 - r["confidence"], 3),
            "triggered_indicators": __import__("json").loads(r["indicators"] or "[]"), "recommended_action": r["recommended_action"], "model_version": r["model_version"]}
