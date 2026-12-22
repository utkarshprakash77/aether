"""All dashboard / report numbers come from here (SQL over the real tables). Nothing is hardcoded."""
from __future__ import annotations
from .db import jload, query, scalar
from .vendor import engine as V

FLAGGED = "('HIGH','CRITICAL')"


def overview() -> dict:
    t = query("SELECT COALESCE(SUM(n),0) n, COALESCE(SUM(amount),0) v, MIN(txn_date) t0, MAX(txn_date) t1 FROM txn_rollup")[0]
    f = query(f"SELECT COALESCE(SUM(n),0) n, COALESCE(SUM(amount),0) v FROM txn_rollup WHERE risk_class IN {FLAGGED}")[0]
    c = query("SELECT COALESCE(SUM(n),0) n, COALESCE(SUM(amount),0) v FROM txn_rollup WHERE risk_class='CRITICAL'")[0]
    vs = V.summary()
    return {"transactions": t["n"], "transaction_value": t["v"], "data_from": t["t0"], "data_to": t["t1"], "fraud_alerts": f["n"], "alert_value": f["v"],
            "high_risk_transactions": c["n"], "high_risk_value": c["v"], "alert_rate": f["n"] / t["n"] if t["n"] else 0,
            "vendor_spend": vs["total"], "vendors": vs["vendors"], "invoices": vs["invoices"], "pipeline": pipeline_health(),
            "open_approvals": scalar("SELECT COUNT(*) FROM approvals WHERE status='PENDING'"), "model": active_model_brief()}


def active_model_brief() -> dict | None:
    r = query("SELECT version, metrics, thresholds, trained_at FROM model_registry WHERE active=1 ORDER BY trained_at DESC LIMIT 1")
    if not r: return None
    m = jload(r[0]["metrics"], {}); t = m.get("test", {})
    return {"version": r[0]["version"], "trained_at": r[0]["trained_at"], "roc_auc": t.get("roc_auc"), "precision": t.get("precision"), "recall": t.get("recall"), "f1": t.get("f1")}


def model_detail() -> dict | None:
    r = query("SELECT version, metrics, thresholds, params, trained_at FROM model_registry WHERE active=1 ORDER BY trained_at DESC LIMIT 1")
    if not r: return None
    return {"version": r[0]["version"], "trained_at": r[0]["trained_at"], "metrics": jload(r[0]["metrics"]), "thresholds": jload(r[0]["thresholds"]), "params": jload(r[0]["params"])}


def pipeline_health() -> dict:
    runs = query("SELECT run_id, kind, status, rows_in, rows_rejected, throughput_rps, started_at, finished_at FROM pipeline_runs ORDER BY started_at DESC LIMIT 20")
    if not runs: return {"status": "NO_RUNS", "runs": 0}
    ok = sum(r["status"] == "SUCCEEDED" for r in runs); last = runs[0]
    rej = sum(r["rows_rejected"] or 0 for r in runs); tot = sum(r["rows_in"] or 0 for r in runs)
    status = "HEALTHY" if last["status"] == "SUCCEEDED" and ok / len(runs) >= .8 else "DEGRADED" if last["status"] == "SUCCEEDED" else "FAILING"
    return {"status": status, "runs": len(runs), "success_rate": ok / len(runs), "last_run": last, "reject_rate": rej / tot if tot else 0}


def risk_distribution() -> list[dict]:
    agg = {r["bin"]: r["n"] for r in query("SELECT bin, n FROM prob_hist")}
    return [{"bin": f"{i*5}-{i*5+5}%", "lo": i * 5, "count": agg.get(i, 0)} for i in range(20)]


def class_counts() -> list[dict]:
    return query("SELECT risk_class, SUM(n) n, SUM(amount) value FROM txn_rollup GROUP BY risk_class ORDER BY n DESC")


def heatmap() -> list[dict]:
    return query("SELECT merchant_category cat, hour_bucket bucket, SUM(n) n, SUM(prob_sum)/SUM(n) avg_prob, SUM(CASE WHEN risk_class IN ('HIGH','CRITICAL') THEN n ELSE 0 END) flagged FROM txn_rollup GROUP BY 1,2 ORDER BY 1,2")


def fraud_trend() -> list[dict]:
    return query("""SELECT txn_date date, SUM(n) total, SUM(CASE WHEN risk_class IN ('HIGH','CRITICAL') THEN n ELSE 0 END) flagged, SUM(CASE WHEN risk_class='CRITICAL' THEN n ELSE 0 END) critical,
                    SUM(prob_sum)/SUM(n) avg_prob, SUM(labelled_fraud) labelled_fraud FROM txn_rollup GROUP BY txn_date ORDER BY txn_date""")


def transactions_page(*, risk_class=None, min_prob=0.0, category=None, date_from=None, date_to=None, limit=50, offset=0, queue_only=False) -> dict:
    w = ["s.fraud_prob >= :mp"]; p: dict = {"mp": min_prob, "lim": limit, "off": offset}
    if risk_class: w.append("s.risk_class = :rc"); p["rc"] = risk_class
    elif queue_only: w.append(f"s.risk_class IN {FLAGGED}")
    if category: w.append("t.merchant_category = :cat"); p["cat"] = category
    if date_from: w.append("t.txn_date >= :d0"); p["d0"] = date_from
    if date_to: w.append("t.txn_date <= :d1"); p["d1"] = date_to
    if queue_only: w.append("(c.status IS NULL OR c.status NOT LIKE 'CLOSED%')")
    where = " AND ".join(w); frm = "FROM fraud_scores s JOIN transactions t ON t.txn_id=s.txn_id LEFT JOIN cases c ON c.txn_id=s.txn_id"
    total = scalar(f"SELECT COUNT(*) {frm} WHERE {where}", **{k: v for k, v in p.items() if k not in ("lim", "off")})
    rows = query(f"""SELECT t.txn_id, t.customer_id, t.ts, t.amount, t.merchant_category, t.country, t.channel, t.device_id, t.account_number, t.card_last4,
                     s.fraud_prob, s.risk_class, s.confidence, s.indicators, s.recommended_action, c.status case_status, c.case_id
                     {frm} WHERE {where} ORDER BY s.fraud_prob DESC, t.ts DESC LIMIT :lim OFFSET :off""", **p)
    for r in rows: r["indicators"] = jload(r["indicators"], [])
    return {"total": total, "rows": rows}
