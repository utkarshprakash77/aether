"""Hybrid fraud scorer: calibrated XGBoost probability + rule indicators + IsolationForest anomaly + SHAP.

Risk class is a pure function of the calibrated probability and the validation-derived thresholds.
Rules and anomaly add *evidence* and feed the confidence estimate; they never override the class (auditability).
`confidence` is an evidence-agreement heuristic (NOT a calibrated probability): 0.6 * threshold-margin + 0.4 * signal agreement.
"""
from __future__ import annotations
import json, joblib
from functools import lru_cache
from pathlib import Path
import numpy as np, pandas as pd
import xgboost as xgb
from .features import FEATURES
from ..db import get_engine, jload, model_registry, query

ACTIONS = {"LOW": "No action — auto-clear", "MEDIUM": "Monitor; request step-up authentication on next activity",
           "HIGH": "Queue for analyst review (SLA 4h); contact customer to verify",
           "CRITICAL": "Hold transaction; immediate investigation; propose card freeze (requires approval)"}

RULES = {  # name -> (vectorised predicate, description)
    "VELOCITY_BURST": (lambda f: f["txn_1h"] >= 4, "≥4 prior transactions in the last hour"),
    "CARD_TESTING_PATTERN": (lambda f: (f["txn_1h"] >= 3) & (f["log_amount"] < np.log1p(15)) & (f["card_present"] == 0), "multiple small card-not-present payments in <1h"),
    "AMOUNT_OUTLIER": (lambda f: f["amount_z"] >= 3.0, "amount ≥3σ above the customer's own history"),
    "NEW_DEVICE_FOREIGN": (lambda f: (f["new_device"] == 1) & (f["is_foreign"] == 1), "first-seen device combined with foreign location"),
    "NEW_DEVICE_HIGH_VALUE": (lambda f: (f["new_device"] == 1) & (f["amount_to_max"] > 1.5), "first-seen device and amount above prior maximum"),
    "NIGHT_HIGH_VALUE": (lambda f: (f["is_night"] == 1) & (f["amount_z"] >= 2.0), "night-time transaction with unusually large amount"),
    "RISKY_MERCHANT_HIGH_VALUE": (lambda f: f["mcc_code"].isin([9, 10, 11, 13]) & (f["log_amount"] > np.log1p(250)), "high-value spend at a high-risk merchant category (jewelry/gambling/crypto/transfer)"),
    "ROOTED_DEVICE": (lambda f: f["device_rooted"] == 1, "device flagged as rooted/jailbroken"),
    "NEW_COUNTRY": (lambda f: f["new_country"] == 1, "first transaction ever from this country"),
}


class FraudScorer:
    def __init__(self, path: Path):
        self.path = Path(path); meta = json.loads((self.path / "meta.json").read_text())
        self.version = meta["version"]; self.thresholds = meta["thresholds"]; self.meta = meta
        self.model = xgb.XGBClassifier(); self.model.load_model(self.path / "model.json")
        b = joblib.load(self.path / "anomaly.joblib"); self.iso, self.iso_ref, self.cal = b["iso"], b["iso_ref"], b["cal"]
        self._explainer = None

    def _classify(self, p):
        t = self.thresholds
        return np.where(p >= t["critical"], "CRITICAL", np.where(p >= t["high"], "HIGH", np.where(p >= t["medium"], "MEDIUM", "LOW")))

    def score(self, feats: pd.DataFrame, with_indicators: bool = True) -> pd.DataFrame:
        X = feats[FEATURES]
        raw = self.model.predict_proba(X)[:, 1]; p = self.cal.predict(raw)
        anom = np.searchsorted(self.iso_ref, -self.iso.score_samples(X)) / len(self.iso_ref)      # percentile in training distribution
        cls = self._classify(p)
        hits = {k: fn(X).to_numpy() for k, (fn, _) in RULES.items()}
        any_rule = np.any(np.vstack(list(hits.values())), axis=0)
        ml_vote = cls != "LOW"; votes = [ml_vote, any_rule, anom >= .97]
        agree = np.mean([(v == ml_vote) for v in votes], axis=0)
        t = self.thresholds; margin = np.minimum(np.abs(p - t["high"]) / max(t["high"], 1 - t["high"], 1e-6), 1.0)
        conf = np.round(.6 * margin + .4 * agree, 3)
        out = pd.DataFrame({"fraud_prob": np.round(p, 5), "risk_class": cls, "anomaly_score": np.round(anom, 4), "confidence": conf,
                            "recommended_action": [ACTIONS[c] for c in cls], "model_version": self.version}, index=feats.index)
        if with_indicators:
            ind = [""] * len(out); names = list(hits)
            nz = np.where((cls != "LOW") | any_rule | (anom >= .99))[0]
            for i in nz:
                items = [{"rule": n, "description": RULES[n][1]} for n in names if hits[n][i]]
                if anom[i] >= .97: items.append({"rule": "ANOMALY_ISOLATION_FOREST", "description": f"feature vector in top {100*(1-anom[i]):.1f}% most anomalous vs training data"})
                ind[i] = json.dumps(items)
            out["indicators"] = ind
        return out

    def explain(self, feat_row: pd.DataFrame, top: int = 6) -> list[dict]:
        """SHAP TreeExplainer contributions (log-odds space of the raw XGBoost margin)."""
        X = feat_row[FEATURES]
        try:
            import shap
            if self._explainer is None: self._explainer = shap.TreeExplainer(self.model)
            sv = np.asarray(self._explainer.shap_values(X))[0]
        except Exception:
            sv = self.model.get_booster().predict(xgb.DMatrix(X), pred_contribs=True)[0][:-1]
        order = np.argsort(-np.abs(sv))[:top]
        return [{"feature": FEATURES[i], "value": float(X.iloc[0, i]), "shap": float(sv[i]), "direction": "increases risk" if sv[i] > 0 else "decreases risk"} for i in order]


@lru_cache(maxsize=1)
def _load(path: str) -> FraudScorer: return FraudScorer(Path(path))


def get_scorer() -> FraudScorer | None:
    rows = query("SELECT artifact_path FROM model_registry WHERE active=1 ORDER BY trained_at DESC LIMIT 1")
    if not rows: return None
    return _load(rows[0]["artifact_path"])


def clear_scorer_cache(): _load.cache_clear()
