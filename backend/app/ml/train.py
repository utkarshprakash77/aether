"""Fraud model training with leakage controls.

Split is CHRONOLOGICAL (train 70% / val 15% / test 15% of the time axis). Features are causal (see features.py).
Class imbalance: scale_pos_weight from TRAIN only + PR-AUC early stopping on VAL. Thresholds are picked on VAL only;
all reported metrics are computed on the untouched TEST window.
"""
from __future__ import annotations
import json, time, joblib
from pathlib import Path
import numpy as np, pandas as pd
import xgboost as xgb
from sklearn.ensemble import IsolationForest
from sklearn.isotonic import IsotonicRegression
from sklearn.metrics import (average_precision_score, brier_score_loss, confusion_matrix, f1_score, precision_recall_curve,
                             precision_score, recall_score, roc_auc_score)
from .features import FEATURES, batch_features
from ..db import get_engine, init_db, jdump, model_registry, utcnow
from ..config import get_settings


def load_dataset(synth_dir: Path, max_rows: int | None = None) -> pd.DataFrame:
    """Reads partitions, drops invalid/dup rows with the SAME validator as the pipeline, builds features per partition."""
    from ..pipeline.validate import validate_and_clean
    cust = pd.read_parquet(synth_dir / "customers.parquet")[["customer_id", "home_country", "account_age_days", "credit_limit"]]
    parts = []
    for p in sorted(synth_dir.glob("transactions-part-*.parquet")):
        raw = pd.read_parquet(p)
        clean, _ = validate_and_clean(raw, cust)
        clean = clean.merge(cust, on="customer_id", how="left", suffixes=("", "_c"))
        feats = batch_features(clean)
        feats["ts"] = clean["ts"].to_numpy(); feats["label"] = clean["label"].to_numpy(); feats["txn_id"] = clean["txn_id"].to_numpy()
        parts.append(feats)
    df = pd.concat(parts, ignore_index=True).sort_values("ts", kind="stable").reset_index(drop=True)
    return df.tail(max_rows) if max_rows else df


def _best_f1_threshold(y, p):
    pr, rc, th = precision_recall_curve(y, p)
    f1 = 2 * pr[:-1] * rc[:-1] / np.maximum(pr[:-1] + rc[:-1], 1e-12)
    return float(th[int(np.nanargmax(f1))])


def _threshold_for(y, p, *, min_precision=None, min_recall=None):
    pr, rc, th = precision_recall_curve(y, p)
    if min_precision is not None:
        ok = np.where(pr[:-1] >= min_precision)[0]
        return float(th[ok[0]]) if len(ok) else float(th[-1])
    ok = np.where(rc[:-1] >= min_recall)[0]
    return float(th[ok[-1]]) if len(ok) else float(th[0])


def evaluate(y, p, thr) -> dict:
    yhat = (p >= thr).astype(int)
    tn, fp, fn, tp = confusion_matrix(y, yhat, labels=[0, 1]).ravel()
    return {"precision": float(precision_score(y, yhat, zero_division=0)), "recall": float(recall_score(y, yhat)), "f1": float(f1_score(y, yhat)),
            "roc_auc": float(roc_auc_score(y, p)), "pr_auc": float(average_precision_score(y, p)), "brier": float(brier_score_loss(y, p)),
            "confusion_matrix": {"tn": int(tn), "fp": int(fp), "fn": int(fn), "tp": int(tp)}, "threshold": float(thr), "n": int(len(y)), "positives": int(y.sum())}


def train(synth_dir: Path | None = None, out_dir: Path | None = None, seed: int = 42, n_estimators: int = 400, max_rows: int | None = None) -> dict:
    cfg = get_settings(); synth_dir = synth_dir or cfg.synth_dir; out_dir = out_dir or cfg.model_dir
    init_db(); t0 = time.perf_counter(); df = load_dataset(synth_dir, max_rows); t_feat = time.perf_counter() - t0
    n = len(df); i1, i2 = int(n * .70), int(n * .85)
    tr, va, te = df.iloc[:i1], df.iloc[i1:i2], df.iloc[i2:]
    Xtr, ytr, Xva, yva, Xte, yte = tr[FEATURES], tr.label.to_numpy(), va[FEATURES], va.label.to_numpy(), te[FEATURES], te.label.to_numpy()
    spw = float((ytr == 0).sum() / max(ytr.sum(), 1))
    params = dict(n_estimators=n_estimators, max_depth=6, learning_rate=.07, subsample=.8, colsample_bytree=.8, min_child_weight=3, reg_lambda=2.0,
                  scale_pos_weight=min(spw, 50.0), tree_method="hist", eval_metric="aucpr", early_stopping_rounds=30, random_state=seed, n_jobs=4)
    model = xgb.XGBClassifier(**params); t1 = time.perf_counter()
    model.fit(Xtr, ytr, eval_set=[(Xva, yva)], verbose=False); t_fit = time.perf_counter() - t1
    iso = IsolationForest(n_estimators=100, contamination="auto", random_state=seed, n_jobs=4).fit(Xtr.sample(min(len(Xtr), 200_000), random_state=seed))
    iso_ref = np.sort(-iso.score_samples(Xtr.sample(min(len(Xtr), 100_000), random_state=seed)))
    # isotonic calibration fitted on VALIDATION only (scale_pos_weight distorts raw probabilities); test stays untouched
    rva = model.predict_proba(Xva)[:, 1]; cal = IsotonicRegression(out_of_bounds="clip", y_min=0, y_max=1).fit(rva, yva)
    pva = cal.predict(rva); pte = cal.predict(model.predict_proba(Xte)[:, 1])
    t_f1 = _best_f1_threshold(yva, pva)
    # CRITICAL = calibrated P(fraud) >= 0.90 (a meaningful, stable definition on the calibrated scale). The previous "precision>=90% on validation" rule could
    # land on the same plateau value as the F1 threshold and collapse the HIGH band to nothing.
    thresholds = {"medium": min(_threshold_for(yva, pva, min_recall=.9), t_f1), "high": t_f1, "critical": max(.90, t_f1 + 1e-6)}
    metrics = {"test": evaluate(yte, pte, thresholds["high"]), "validation": evaluate(yva, pva, thresholds["high"]),
               "split": {"train": [str(tr.ts.min()), str(tr.ts.max()), len(tr)], "val": [str(va.ts.min()), str(va.ts.max()), len(va)], "test": [str(te.ts.min()), str(te.ts.max()), len(te)]},
               "class_balance_train": {"neg": int((ytr == 0).sum()), "pos": int(ytr.sum()), "scale_pos_weight": params["scale_pos_weight"]},
               "best_iteration": int(model.best_iteration), "calibration": "isotonic (fit on validation)", "timing_s": {"feature_build": round(t_feat, 2), "xgb_fit": round(t_fit, 2)}}
    # baseline: single feature (z-score) to show lift; rules-only is evaluated in tests
    metrics["baseline_amount_z_roc_auc"] = float(roc_auc_score(yte, te["amount_z"]))
    imp = dict(zip(FEATURES, map(float, model.feature_importances_))); metrics["feature_importance"] = dict(sorted(imp.items(), key=lambda kv: -kv[1]))
    # daily detection trend on test window
    tmp = te[["ts", "label"]].copy(); tmp["pred"] = (pte >= thresholds["high"]).astype(int); tmp["d"] = tmp.ts.dt.strftime("%Y-%m-%d")
    metrics["test_daily"] = [{"date": d, "fraud": int(g.label.sum()), "flagged": int(g.pred.sum()), "caught": int(((g.pred == 1) & (g.label == 1)).sum())} for d, g in tmp.groupby("d")]
    version = "xgb-" + time.strftime("%Y%m%d-%H%M%S"); d = out_dir / version; d.mkdir(parents=True, exist_ok=True)
    model.save_model(d / "model.json"); joblib.dump({"iso": iso, "iso_ref": iso_ref, "cal": cal}, d / "anomaly.joblib")
    meta = {"version": version, "features": FEATURES, "thresholds": thresholds, "metrics": metrics, "params": {k: v for k, v in params.items()}}
    (d / "meta.json").write_text(json.dumps(meta, indent=1, default=str))
    with get_engine().begin() as c:
        c.execute(model_registry.update().values(active=0))
        c.execute(model_registry.insert().values(version=version, trained_at=utcnow(), metrics=jdump(metrics), thresholds=jdump(thresholds),
                                                 params=jdump(meta["params"]), artifact_path=str(d), active=1))
    return meta
