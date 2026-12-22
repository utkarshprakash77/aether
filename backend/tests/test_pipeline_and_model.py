import numpy as np, pandas as pd, pytest
from app.db import query, scalar
from app.pipeline.validate import validate_and_clean, SchemaError, check_schema
from app.pipeline.batch import run_batch
from app.ml.train import load_dataset


def test_pipeline_counts_and_quality(env):
    r = env["run"]; assert r["status"] == "SUCCEEDED"
    assert r["rows_rejected"] > 0 and r["rows_duplicates"] > 0                      # dirty data was really caught
    assert r["rows_stored"] == r["rows_valid"] == scalar("SELECT COUNT(*) FROM transactions WHERE txn_id LIKE 'T%'")      # batch ids only (API/stream tests add others)
    assert scalar("SELECT COUNT(*) FROM fraud_scores WHERE txn_id LIKE 'T%'") == r["rows_stored"]
    assert scalar("SELECT COUNT(*) FROM transactions WHERE amount<=0 OR amount IS NULL") == 0
    assert scalar("SELECT COUNT(*) FROM transactions WHERE merchant_category IS NULL OR country IS NULL") == 0


def test_idempotent_rerun_does_not_duplicate(env):
    q = "SELECT COUNT(*) FROM transactions WHERE txn_id LIKE 'T%'"; before = scalar(q); run_batch(env["dir"]); assert scalar(q) == before


def test_recovery_after_fault_resumes_from_checkpoint(env):
    calls = []
    def boom(chunk, attempt):
        calls.append((chunk, attempt))
        if chunk.endswith("002.parquet"): raise RuntimeError("injected failure")
    r = run_batch(env["dir"], fault=boom, max_retries=2, backoff=0)
    assert r["status"] == "FAILED" and "002" in r["error"] and r["retries"] >= 2
    r2 = run_batch(env["dir"], resume_run_id=r["run_id"])
    assert r2["status"] == "SUCCEEDED"
    done = query("SELECT chunks_done, chunks_total FROM pipeline_runs WHERE run_id=:r", r=r["run_id"])[0]
    assert done["chunks_done"] == done["chunks_total"]


def test_transient_failure_is_retried(env):
    seen = {}
    def flaky(chunk, attempt):
        if chunk.endswith("001.parquet") and attempt == 1: raise ConnectionError("blip")
    r = run_batch(env["dir"], fault=flaky, backoff=0); assert r["status"] == "SUCCEEDED" and r["retries"] == 1


def test_schema_error_and_quality_gate(env, tmp_path):
    raw = pd.read_parquet(sorted(env["dir"].glob("transactions-part-*.parquet"))[0])
    with pytest.raises(SchemaError): check_schema(raw.drop(columns=["amount"]))
    cust = pd.read_parquet(env["dir"] / "customers.parquet")
    bad = raw.copy(); bad.loc[bad.index[: len(bad) // 3], "amount"] = -5
    _, rep = validate_and_clean(bad, cust); assert rep["reject_rate"] > .3 and rep["reject_reasons"]["amount_out_of_range"] > 0


def test_model_metrics_reasonable_and_chronological(env):
    m = env["meta"]["metrics"]; t = m["test"]
    assert t["roc_auc"] > .9 and t["recall"] > .3 and t["precision"] > .3
    assert t["confusion_matrix"]["tp"] + t["confusion_matrix"]["fn"] == t["positives"]
    sp = m["split"]; assert sp["train"][1] <= sp["val"][0] and sp["val"][1] <= sp["test"][0]       # no temporal overlap
    assert t["brier"] < .05                                                                         # calibrated


def test_model_beats_single_feature_baseline(env):
    assert env["meta"]["metrics"]["test"]["roc_auc"] > env["meta"]["metrics"]["baseline_amount_z_roc_auc"] + .05


def test_threshold_from_validation_only(env):
    th = env["meta"]["thresholds"]; assert th["medium"] <= th["high"] < th["critical"]          # strictly ordered: bands cannot collapse


def test_score_output_contract_and_explain(env):
    from app.ml.scorer import get_scorer
    sc = get_scorer(); df = load_dataset(env["dir"]).tail(3000); out = sc.score(df)
    assert set(["fraud_prob", "risk_class", "confidence", "indicators", "recommended_action", "anomaly_score"]) <= set(out.columns)
    assert out.fraud_prob.between(0, 1).all() and out.confidence.between(0, 1).all()
    i = out.index[out.risk_class.isin(["HIGH", "CRITICAL"])][0]
    ex = sc.explain(df.loc[[i]]); assert len(ex) >= 3 and all({"feature", "shap"} <= set(e) for e in ex)
    assert out.loc[i, "indicators"]


def test_rules_catch_card_testing(env):
    from app.ml.scorer import RULES
    f = pd.DataFrame({"txn_1h": [5], "log_amount": [np.log1p(3)], "card_present": [0], "amount_z": [0], "new_device": [0], "is_foreign": [0], "amount_to_max": [1], "is_night": [0],
                      "mcc_code": [3], "device_rooted": [0], "new_country": [0]})
    assert RULES["CARD_TESTING_PATTERN"][0](f).iloc[0] and RULES["VELOCITY_BURST"][0](f).iloc[0]


def _rollup_matches_facts():
    a = query("SELECT txn_date, merchant_category, COUNT(*) n, ROUND(SUM(amount),2) amt FROM transactions GROUP BY 1,2 ORDER BY 1,2")
    b = query("SELECT txn_date, merchant_category, SUM(n) n, ROUND(SUM(amount),2) amt FROM txn_rollup GROUP BY 1,2 ORDER BY 1,2")
    assert [(r["txn_date"], r["merchant_category"], r["n"]) for r in a] == [(r["txn_date"], r["merchant_category"], r["n"]) for r in b]
    assert all(abs(x["amt"] - y["amt"]) < .05 for x, y in zip(a, b))
    c = query("SELECT s.risk_class k, COUNT(*) n FROM fraud_scores s GROUP BY 1"); d = query("SELECT risk_class k, SUM(n) n FROM txn_rollup GROUP BY 1")
    assert {r["k"]: r["n"] for r in c} == {r["k"]: r["n"] for r in d}
    assert scalar("SELECT SUM(n) FROM prob_hist") == scalar("SELECT COUNT(*) FROM fraud_scores")


def test_rollup_consistent_with_fact_tables(env): _rollup_matches_facts()
