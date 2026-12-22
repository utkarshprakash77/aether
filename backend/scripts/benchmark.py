"""Reproducible benchmarks. Everything is measured on THIS machine in an isolated temp DB; results are written to JSON/Markdown.
    python -m scripts.benchmark --transactions 1000000 --scale-test 5000000 --out ../docs/BENCHMARKS.md
Nothing is extrapolated: `--scale-test` is a DB-less run (generate -> validate -> features -> score) reported separately and labelled as such."""
from __future__ import annotations
import argparse, json, os, platform, subprocess, sys, tempfile, time
from pathlib import Path


def hw() -> dict:
    cpu = next((l.split(":")[1].strip() for l in open("/proc/cpuinfo") if l.startswith("model name")), platform.processor())
    mem = int(next(l for l in open("/proc/meminfo") if l.startswith("MemTotal")).split()[1]) / 1024 / 1024
    return {"cpu": cpu, "cores": os.cpu_count(), "ram_gb": round(mem, 1), "os": platform.platform(), "python": sys.version.split()[0]}


def pct(xs, p):
    import numpy as np; return float(np.percentile(xs, p))


def main():
    ap = argparse.ArgumentParser(); ap.add_argument("--transactions", type=int, default=1_000_000); ap.add_argument("--customers", type=int, default=20_000)
    ap.add_argument("--scale-test", type=int, default=0); ap.add_argument("--workflows", type=int, default=20); ap.add_argument("--queries", type=int, default=50)
    ap.add_argument("--out", default=None); a = ap.parse_args()
    tmp = Path(tempfile.mkdtemp(prefix="aether-bench-")); os.environ.update({"AETHER_DATABASE_URL": f"sqlite:///{tmp}/b.db", "AETHER_DATA_DIR": str(tmp), "AETHER_CHECKPOINT_DB": str(tmp / "ck.db")})
    import numpy as np, pandas as pd
    from app.config import get_settings
    from app.db import init_db, query
    init_db(); s = get_settings(); d = s.synth_dir; R: dict = {"hardware": hw(), "config": vars(a)}
    from app.data.generator import gen_invoices, gen_vendors, write_transactions
    t = time.perf_counter(); g = write_transactions(d, a.transactions, a.customers, 8, 180, 11); R["generation"] = {"rows": g["rows"], "seconds": g["seconds"], "rows_per_s": round(g["rows"] / g["seconds"])}
    v = gen_vendors(); v.to_parquet(d / "vendors.parquet"); gen_invoices(v).to_parquet(d / "invoices.parquet")
    from app.ml.train import train
    t = time.perf_counter(); meta = train(d, s.model_dir); R["training"] = {"seconds": round(time.perf_counter() - t, 1), "timing": meta["metrics"]["timing_s"], "test": {k: meta["metrics"]["test"][k] for k in ("precision", "recall", "f1", "roc_auc", "pr_auc", "brier")}}
    from app.pipeline.batch import run_batch
    r = run_batch(d); R["batch_ingestion"] = {**{k: r[k] for k in ("rows_in", "rows_valid", "rows_rejected", "rows_duplicates", "rows_stored", "seconds")}, "rows_per_s": round(r["rows_in"] / r["seconds"]), "stage_seconds": r["stage_seconds"]}
    # --- fraud scoring latency
    from app.ml.scorer import get_scorer; from app.ml.features import OnlineFeatureStore, FEATURES
    sc = get_scorer(); df = pd.read_parquet(sorted(d.glob("transactions-part-*"))[0]).merge(pd.read_parquet(d / "customers.parquet")[["customer_id", "home_country", "account_age_days", "credit_limit"]], on="customer_id").head(100_000)
    from app.ml.features import batch_features
    f = batch_features(df); t = time.perf_counter(); sc.score(f); dt = time.perf_counter() - t
    R["scoring_batch"] = {"rows": len(f), "seconds": round(dt, 3), "rows_per_s": round(len(f) / dt)}
    store = OnlineFeatureStore(); cust = pd.read_parquet(d / "customers.parquet").set_index("customer_id"); ev = df.sort_values("ts").head(3000).to_dict("records"); lat = []
    for e in ev[:1500]: c = cust.loc[e["customer_id"]]; store.update(e)
    for e in ev[1500:]:
        c = cust.loc[e["customer_id"]]; t = time.perf_counter(); row = store.features(e, c["home_country"], int(c["account_age_days"]), float(c["credit_limit"])); sc.score(pd.DataFrame([row], columns=FEATURES), with_indicators=True); lat.append((time.perf_counter() - t) * 1000); store.update(e)
    R["scoring_single_event_ms"] = {"n": len(lat), "p50": round(pct(lat, 50), 2), "p95": round(pct(lat, 95), 2), "p99": round(pct(lat, 99), 2)}
    # --- streaming
    from app.pipeline.stream import run_stream
    st = run_stream(10_000, 500); R["stream"] = {k: st[k] for k in ("bus", "events", "seconds", "throughput_eps", "latency_ms_p50", "latency_ms_p95")}
    # --- agents
    from app.agents import graph as G
    ids = [x["txn_id"] for x in query("SELECT txn_id FROM fraud_scores WHERE risk_class IN ('CRITICAL','HIGH','MEDIUM','LOW') GROUP BY txn_id ORDER BY MAX(fraud_prob) DESC LIMIT :n", n=a.workflows)]
    wl = []
    for i in ids:
        t = time.perf_counter(); G.start_workflow("transaction", {"txn_id": i}, "bench"); wl.append((time.perf_counter() - t) * 1000)
    R["agent_workflow_ms"] = {"n": len(wl), "p50": round(pct(wl, 50), 1), "p95": round(pct(wl, 95), 1), "note": "5 agents/stages, durable checkpointing, DB logging; up to human gate"}
    # --- NL queries
    from app.analytics import agent as A
    qs = A.EXAMPLES * (a.queries // len(A.EXAMPLES) + 1); ql = []
    for q in qs[: a.queries]: t = time.perf_counter(); A.answer(q, "bench"); ql.append((time.perf_counter() - t) * 1000)
    R["nl_query_ms"] = {"n": len(ql), "p50": round(pct(ql, 50), 1), "p95": round(pct(ql, 95), 1), "max": round(max(ql), 1)}
    # --- DB-less scale test
    if a.scale_test:
        from app.data.generator import gen_customers, gen_transactions_partition
        from app.pipeline.validate import validate_and_clean
        P = max(1, a.scale_test // 500_000); nc = max(a.customers, a.scale_test // 100); cu = gen_customers(nc, 3); tot = 0; tg = tv = tf = ts = 0.0; t0 = time.perf_counter()
        for k in range(P):
            sub = cu[cu.customer_id % P == k].reset_index(drop=True); n = a.scale_test // P
            t = time.perf_counter(); x = gen_transactions_partition(sub, n, pd.Timestamp("2026-01-01"), 180, k, k, dirty=True); tg += time.perf_counter() - t
            t = time.perf_counter(); x, _ = validate_and_clean(x, cu); x = x.merge(cu[["customer_id", "home_country", "account_age_days", "credit_limit"]], on="customer_id"); tv += time.perf_counter() - t
            t = time.perf_counter(); ft = batch_features(x); tf += time.perf_counter() - t
            t = time.perf_counter(); sc.score(ft, with_indicators=False); ts += time.perf_counter() - t; tot += len(x)
        wall = time.perf_counter() - t0
        R["scale_test_no_db"] = {"rows": tot, "partitions": P, "wall_s": round(wall, 1), "pipeline_s_excl_generation": round(wall - tg, 1), "rows_per_s_excl_generation": round(tot / (wall - tg)), "generate_s": round(tg, 1), "validate_s": round(tv, 1), "features_s": round(tf, 1), "score_s": round(ts, 1),
                                 "peak_note": "partition-at-a-time; memory bounded by one partition", "scope": "validate+features+scoring only (no DB write)"}
    out = json.dumps(R, indent=1); print(out)
    if a.out:
        Path(a.out).write_text(render(R)); Path(a.out).with_suffix(".json").write_text(out)


def render(R: dict) -> str:
    h = R["hardware"]; L = ["# AETHER — Benchmark report", "", "Generated by `python -m scripts.benchmark` (reproducible; see command at bottom). All numbers measured, none extrapolated.", "",
         f"**Hardware**: {h['cpu']} · {h['cores']} vCPU · {h['ram_gb']} GB RAM · {h['os']} · Python {h['python']}", "**Database**: SQLite (WAL) on local disk — a client/server DB (PostgreSQL) will differ.", ""]
    g, b, tr = R["generation"], R["batch_ingestion"], R["training"]
    L += ["## Results", "| Benchmark | Result |", "|---|---|", f"| Synthetic generation | {g['rows']:,} rows in {g['seconds']}s ({g['rows_per_s']:,} rows/s) |",
          f"| Batch ingestion (validate→features→score→store) | {b['rows_in']:,} rows in {b['seconds']}s = **{b['rows_per_s']:,} rows/s**; {b['rows_rejected']:,} rejected, {b['rows_duplicates']:,} duplicates removed |",
          f"| &nbsp;&nbsp;stage seconds | {b['stage_seconds']} |", f"| Model training | {tr['seconds']}s total ({tr['timing']}) |",
          f"| Batch scoring (model only) | {R['scoring_batch']['rows_per_s']:,} rows/s ({R['scoring_batch']['rows']:,} rows in {R['scoring_batch']['seconds']}s) |",
          f"| Single-event scoring latency (online features + model) | p50 {R['scoring_single_event_ms']['p50']} ms · p95 {R['scoring_single_event_ms']['p95']} ms · p99 {R['scoring_single_event_ms']['p99']} ms |",
          f"| Streaming (bus={R['stream']['bus']}) | {R['stream']['events']:,} events, {R['stream']['throughput_eps']:,} events/s, end-to-end latency p50 {R['stream']['latency_ms_p50']:.0f} ms / p95 {R['stream']['latency_ms_p95']:.0f} ms (includes micro-batch queueing) |",
          f"| Agent workflow (txn→intel→fraud→risk→decision, to approval gate) | p50 {R['agent_workflow_ms']['p50']} ms · p95 {R['agent_workflow_ms']['p95']} ms (n={R['agent_workflow_ms']['n']}) |",
          f"| NL analytics query end-to-end | p50 {R['nl_query_ms']['p50']} ms · p95 {R['nl_query_ms']['p95']} ms · max {R['nl_query_ms']['max']} ms (n={R['nl_query_ms']['n']}) |"]
    if "scale_test_no_db" in R:
        s = R["scale_test_no_db"]; L += [f"| **Scale test, no DB** ({s['scope']}) | {s['rows']:,} rows in {s['partitions']} partitions: {s['rows_per_s_excl_generation']:,} rows/s excluding generation (validate {s['validate_s']}s, features {s['features_s']}s, score {s['score_s']}s; wall {s['wall_s']}s incl. generation {s['generate_s']}s) |"]
    t = tr["test"]; L += ["", "## Fraud model (chronological held-out test; synthetic data)", f"precision {t['precision']:.3f} · recall {t['recall']:.3f} · F1 {t['f1']:.3f} · ROC-AUC {t['roc_auc']:.3f} · PR-AUC {t['pr_auc']:.3f} · Brier {t['brier']:.4f}", "",
          "## Honest scope", "- Dataset sizes above are what was actually run. The platform has **not** been run at 50M rows here; the partitioned design (entity-keyed Parquet partitions, per-partition checkpoints, optional PySpark job) is built for that, and the DB-less scale test shows partition-at-a-time throughput.",
          "- The SQLite store is the bottleneck for end-to-end ingestion (see `store` stage seconds); PostgreSQL `COPY` or Parquet-only analytics would be used at larger scale.", "", f"Reproduce: `python -m scripts.benchmark --transactions {R['config']['transactions']} --scale-test {R['config']['scale_test']}`"]
    return "\n".join(L)

if __name__ == "__main__": main()
