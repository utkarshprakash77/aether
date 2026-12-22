"""Batch pipeline: Ingest -> Validate -> Clean -> Transform -> Feature engineering -> ML scoring -> Store.

Unit of work = one entity-partitioned Parquet file (a "chunk"). Each chunk is retried with exponential back-off, and a JSON
checkpoint (list of finished chunks + counters) is persisted after every chunk so `resume_run_id` continues after a crash.
Stores are idempotent (INSERT OR IGNORE / ON CONFLICT DO NOTHING), so replaying a chunk never duplicates rows.
"""
from __future__ import annotations
import time, uuid, logging
from pathlib import Path
from typing import Callable
import numpy as np, pandas as pd
from sqlalchemy import update
from .validate import validate_and_clean, SchemaError
from ..db import (get_engine, init_db, insert_ignore, jdump, jload, pipeline_runs, rejected_records, transactions, fraud_scores,
                  customers as customers_t, vendors as vendors_t, invoices as invoices_t, utcnow)
from ..ml.features import batch_features
from ..ml.scorer import get_scorer
from ..cache import cache

log = logging.getLogger("aether.pipeline")
QUALITY_GATE = 0.05
STAGES = ["ingest", "validate", "clean", "transform", "features", "score", "store"]


class QualityGateError(Exception): ...


def txn_rows(df: pd.DataFrame) -> pd.DataFrame:
    o = pd.DataFrame({"txn_id": df["txn_id"], "customer_id": df["customer_id"], "ts": df["ts"], "txn_date": df["ts"].dt.strftime("%Y-%m-%d"),
                      "txn_month": df["ts"].dt.strftime("%Y-%m"), "hour": df["ts"].dt.hour, "dow": df["ts"].dt.day_of_week, "amount": df["amount"],
                      "merchant_id": df["merchant_id"], "merchant_category": df["merchant_category"], "country": df["country"], "channel": df["channel"],
                      "device_id": df["device_id"], "device_rooted": df["device_rooted"], "account_number": df["account_number"], "card_last4": df["card_last4"],
                      "synthetic_fraud_label": df["label"] if "label" in df else 0})
    return o


def _records(df: pd.DataFrame) -> list[dict]:
    df = df.copy()
    for c in df.columns:
        if str(df[c].dtype).startswith("datetime"): df[c] = df[c].dt.to_pydatetime()
    return df.astype(object).where(df.notna(), None).to_dict("records")


def store_chunk(conn, clean: pd.DataFrame, scores: pd.DataFrame | None) -> int:
    from ..db import insert_df_ignore
    n = insert_df_ignore(conn, transactions, txn_rows(clean))
    if scores is not None:
        s = scores.copy(); s.insert(0, "txn_id", clean["txn_id"].to_numpy()); s["scored_at"] = utcnow()
        if "indicators" not in s: s["indicators"] = None
        s["indicators"] = s["indicators"].replace("", None); insert_df_ignore(conn, fraud_scores, s)
    return n


def load_reference_data(synth_dir: Path) -> pd.DataFrame:
    """Customers + vendors + invoices are small reference datasets: load once (idempotent)."""
    cust = pd.read_parquet(synth_dir / "customers.parquet")
    with get_engine().begin() as c:
        insert_ignore(c, customers_t, _records(cust))
        if (synth_dir / "vendors.parquet").exists():
            insert_ignore(c, vendors_t, _records(pd.read_parquet(synth_dir / "vendors.parquet").assign(onboarded=lambda d: d["onboarded"].astype(str).str[:10])))
            inv = pd.read_parquet(synth_dir / "invoices.parquet")
            insert_ignore(c, invoices_t, _records(inv[[x.name for x in invoices_t.columns]]))
    return cust


def run_batch(synth_dir: Path, *, resume_run_id: str | None = None, score: bool = True, fault: Callable[[str, int], None] | None = None,
              max_retries: int = 3, backoff: float = .2, files: list[str] | None = None) -> dict:
    init_db(); eng = get_engine(); synth_dir = Path(synth_dir)
    cust = load_reference_data(synth_dir)
    chunks = sorted(synth_dir.glob("transactions-part-*.parquet")) if not files else [synth_dir / f for f in files]
    scorer = get_scorer() if score else None
    if resume_run_id:
        run = eng.connect().execute(pipeline_runs.select().where(pipeline_runs.c.run_id == resume_run_id)).mappings().first()
        if not run: raise KeyError(resume_run_id)
        run_id = resume_run_id; ck = jload(run["checkpoint"], {"done": []}); timings = jload(run["stage_timings"], {}); counters = {k: run[k] or 0 for k in
            ("rows_in", "rows_valid", "rows_rejected", "rows_duplicates", "rows_scored", "rows_stored", "retries")}
        quality = jload(run["quality"], {"chunks": []})
        with eng.begin() as c: c.execute(update(pipeline_runs).where(pipeline_runs.c.run_id == run_id).values(status="RUNNING", error=None))
    else:
        run_id = "batch-" + uuid.uuid4().hex[:10]; ck = {"done": []}; timings = {}; quality = {"chunks": []}
        counters = dict.fromkeys(("rows_in", "rows_valid", "rows_rejected", "rows_duplicates", "rows_scored", "rows_stored", "retries"), 0)
        with eng.begin() as c: c.execute(pipeline_runs.insert().values(run_id=run_id, kind="batch", dataset=str(synth_dir), status="RUNNING", started_at=utcnow(),
                                                                       chunks_total=len(chunks), chunks_done=0, checkpoint=jdump(ck)))
    t_run = time.perf_counter(); status = "SUCCEEDED"; err = None
    def tick(stage, t0): timings[stage] = round(timings.get(stage, 0) + time.perf_counter() - t0, 4)
    for ch in chunks:
        if ch.name in ck["done"]: continue
        for attempt in range(1, max_retries + 1):
            try:
                if fault: fault(ch.name, attempt)
                t = time.perf_counter(); raw = pd.read_parquet(ch); tick("ingest", t)
                t = time.perf_counter(); clean, rep = validate_and_clean(raw, cust); tick("validate+clean", t)
                if rep["reject_rate"] > QUALITY_GATE: raise QualityGateError(f"{ch.name}: reject rate {rep['reject_rate']:.1%} > {QUALITY_GATE:.0%}")
                t = time.perf_counter(); clean = clean.merge(cust[["customer_id", "home_country", "account_age_days", "credit_limit"]], on="customer_id", how="left"); tick("transform", t)
                t = time.perf_counter(); feats = batch_features(clean); tick("features", t)
                sc = None
                if scorer is not None:
                    t = time.perf_counter(); sc = scorer.score(feats); tick("score", t)
                t = time.perf_counter()
                with eng.begin() as conn:
                    n = store_chunk(conn, clean, sc)
                    if rep["rejected_samples"]:
                        conn.execute(rejected_records.insert(), [{"run_id": run_id, "reason": r["reason"], "payload": r["payload"][:2000]} for r in rep["rejected_samples"]])
                tick("store", t)
                counters["rows_in"] += rep["rows_in"]; counters["rows_valid"] += rep["rows_valid"]; counters["rows_rejected"] += rep["rows_rejected"]
                counters["rows_duplicates"] += rep["rows_duplicates"]; counters["rows_stored"] += n; counters["rows_scored"] += len(sc) if sc is not None else 0
                quality["chunks"].append({"chunk": ch.name, **{k: rep[k] for k in ("rows_in", "rows_valid", "rows_rejected", "rows_duplicates", "imputed_category", "imputed_country", "reject_reasons", "null_rates", "schema_drift_columns")}})
                ck["done"].append(ch.name)
                with eng.begin() as c: c.execute(update(pipeline_runs).where(pipeline_runs.c.run_id == run_id).values(chunks_done=len(ck["done"]), checkpoint=jdump(ck),
                                                 stage_timings=jdump(timings), quality=jdump(quality), **counters))
                break
            except QualityGateError as e:
                status, err = "FAILED_QUALITY_GATE", str(e); break
            except SchemaError as e:
                status, err = "FAILED_SCHEMA", str(e); break
            except Exception as e:                                    # transient: retry w/ exponential back-off
                counters["retries"] += 1; log.warning("chunk %s attempt %d failed: %s", ch.name, attempt, e)
                if attempt == max_retries: status, err = "FAILED", f"{ch.name}: {e!r}"
                else: time.sleep(backoff * 2 ** (attempt - 1))
        if status != "SUCCEEDED": break
    dur = time.perf_counter() - t_run
    with eng.begin() as c:
        c.execute(update(pipeline_runs).where(pipeline_runs.c.run_id == run_id).values(status=status, finished_at=utcnow(), error=err, stage_timings=jdump(timings),
                  throughput_rps=round(counters["rows_in"] / dur, 1) if dur > 0 else None, **counters))
    from .. import rollup; rollup.refresh(); cache.bump()
    return {"run_id": run_id, "status": status, "error": err, "seconds": round(dur, 3), "stage_seconds": timings, **counters}
