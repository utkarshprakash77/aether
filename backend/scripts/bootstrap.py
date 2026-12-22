"""One-shot setup: generate data -> create schema/users -> train model -> run batch pipeline (scores + stores). Idempotent with --if-empty."""
from __future__ import annotations
import argparse
from pathlib import Path
from app.config import get_settings
from app.db import init_db, scalar


def main():
    ap = argparse.ArgumentParser(); ap.add_argument("--transactions", type=int, default=400_000); ap.add_argument("--customers", type=int, default=5000)
    ap.add_argument("--partitions", type=int, default=8); ap.add_argument("--days", type=int, default=180); ap.add_argument("--if-empty", action="store_true")
    a = ap.parse_args(); s = get_settings(); init_db()
    if a.if_empty and (scalar("SELECT COUNT(*) FROM transactions") or 0) > 0: print("database already populated; skipping"); return
    from app.data.generator import gen_invoices, gen_vendors, write_transactions
    from app.ml.train import train
    from app.pipeline.batch import run_batch
    from app.security import seed_users
    d = s.synth_dir; print("generating:", write_transactions(d, a.transactions, a.customers, a.partitions, a.days))
    v = gen_vendors(); v.to_parquet(d / "vendors.parquet", index=False); gen_invoices(v).to_parquet(d / "invoices.parquet", index=False)
    meta = train(d, s.model_dir); t = meta["metrics"]["test"]
    print(f"trained {meta['version']}: ROC-AUC={t['roc_auc']:.3f} precision={t['precision']:.3f} recall={t['recall']:.3f} F1={t['f1']:.3f}")
    print("pipeline:", run_batch(d))
    for u, pw in seed_users().items(): print(f"user {u}: {pw or '(password from AETHER_SEED_PASSWORD)'}")


if __name__ == "__main__": main()
