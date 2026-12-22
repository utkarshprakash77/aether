"""Streaming simulation: producer -> bus (Kafka / in-memory) -> micro-batch consumer
(validate -> clean -> ONLINE causal features -> score -> store). Reports measured throughput and latency percentiles."""
from __future__ import annotations
import time, uuid, threading
import numpy as np, pandas as pd
from .bus import make_bus
from .validate import validate_and_clean
from ..data.generator import gen_transactions_partition, gen_customers
from ..db import get_engine, init_db, jdump, pipeline_runs, query, utcnow
from ..ml.features import FEATURES, OnlineFeatureStore
from ..ml.scorer import get_scorer
from ..cache import cache
from .batch import store_chunk


def make_events(n: int, seed: int = 99, n_customers: int = 400) -> list[dict]:
    """Generates future-dated events for existing customers (same generator => same fraud patterns)."""
    cust_all = pd.read_sql("SELECT * FROM customers", get_engine())
    full = gen_customers(len(cust_all), seed=11).set_index("customer_id")             # recover generator-only behaviour params
    r = np.random.default_rng(seed); ids = r.choice(cust_all.customer_id.to_numpy(), min(n_customers, len(cust_all)), replace=False)
    sub = full.loc[ids].reset_index()
    last = query("SELECT MAX(ts) m FROM transactions")[0]["m"]; start = pd.Timestamp(last) + pd.Timedelta(hours=1)
    df = gen_transactions_partition(sub, n, start, 0.5, seed, 900 + int(r.integers(0, 99)), fraud_rate=.02, dirty=True, prefix="S")
    df["ts"] = df["ts"].astype(str)
    return df.to_dict("records")


def run_stream(n_events: int = 5000, batch_size: int = 500, seed: int = 99, bus=None) -> dict:
    init_db(); eng = get_engine(); scorer = get_scorer(); bus = bus or make_bus()
    cust = pd.read_sql("SELECT * FROM customers", eng); cust_idx = {r.customer_id: (r.home_country, int(r.account_age_days), float(r.credit_limit)) for r in cust.itertuples()}
    events = make_events(n_events, seed); n_events = len(events); run_id = "stream-" + uuid.uuid4().hex[:10]
    with eng.begin() as c: c.execute(pipeline_runs.insert().values(run_id=run_id, kind="stream", dataset=f"bus={bus.name}", status="RUNNING", started_at=utcnow(), checkpoint="{}"))
    ids = {e["customer_id"] for e in events}
    hist = pd.read_sql(f"SELECT customer_id, ts, amount, country, device_id FROM transactions WHERE customer_id IN ({','.join(map(str, ids))})", eng, parse_dates=["ts"])
    store = OnlineFeatureStore(); t_w = time.perf_counter(); warmed = store.warm(hist); warm_s = time.perf_counter() - t_w
    def produce():
        for e in events: e["_produced"] = time.time(); bus.send(e["customer_id"], e)
        bus.flush()
    t0 = time.perf_counter(); th = threading.Thread(target=produce); th.start()
    counters = dict.fromkeys(("rows_in", "rows_valid", "rows_rejected", "rows_duplicates", "rows_scored", "rows_stored"), 0); lat: list[float] = []; got = 0; idle = 0
    try:
        while got < n_events and idle < 30:
            batch = bus.poll(batch_size)
            if not batch: idle += 1; continue
            idle = 0; got += len(batch); df = pd.DataFrame(batch); prod = df.pop("_produced").to_numpy()
            clean, rep = validate_and_clean(df.assign(ts=pd.to_datetime(df["ts"])), cust)
            clean = clean.sort_values("ts", kind="stable").reset_index(drop=True)
            rows = []
            for e in clean.to_dict("records"):
                rows.append(store.features(e, *cust_idx[e["customer_id"]])); store.update(e)
            feats = pd.DataFrame(rows, columns=FEATURES); sc = scorer.score(feats) if scorer is not None and len(feats) else None
            with eng.begin() as conn: n = store_chunk(conn, clean, sc)
            done = time.time(); lat.extend(((done - prod) * 1000).tolist())
            for k in ("rows_valid", "rows_rejected", "rows_duplicates"): counters[k] += rep[k]
            counters["rows_in"] += rep["rows_in"]; counters["rows_stored"] += n; counters["rows_scored"] += len(sc) if sc is not None else 0
    finally:
        th.join(); dur = time.perf_counter() - t0
    status = "SUCCEEDED" if got >= n_events else "FAILED"
    p50, p95 = (float(np.percentile(lat, 50)), float(np.percentile(lat, 95))) if lat else (None, None)
    with eng.begin() as c:
        c.execute(pipeline_runs.update().where(pipeline_runs.c.run_id == run_id).values(status=status, finished_at=utcnow(), throughput_rps=round(got / dur, 1), latency_ms_p50=p50, latency_ms_p95=p95,
                  stage_timings=jdump({"state_warmup_s": round(warm_s, 3), "warm_events": warmed, "batch_size": batch_size}), chunks_total=1, chunks_done=1, **counters))
    from .. import rollup; rollup.refresh(); cache.bump()
    return {"run_id": run_id, "status": status, "bus": bus.name, "events": got, "seconds": round(dur, 3), "throughput_eps": round(got / dur, 1), "latency_ms_p50": p50, "latency_ms_p95": p95, **counters}
