"""Pre-aggregated serving tables. Full rebuild after batch/stream runs (idempotent: replays never double count);
incremental add for single-event API scoring. Dashboard + analytics read these instead of scanning the fact table."""
from __future__ import annotations
from sqlalchemy import text
from .db import get_engine


def refresh() -> dict:
    with get_engine().begin() as c:
        c.execute(text("DELETE FROM txn_rollup")); c.execute(text("DELETE FROM prob_hist"))
        c.execute(text("""INSERT INTO txn_rollup (txn_date, hour_bucket, merchant_category, risk_class, txn_month, n, amount, prob_sum, labelled_fraud)
                          SELECT t.txn_date, t.hour/4, t.merchant_category, COALESCE(s.risk_class,'UNSCORED'), MIN(t.txn_month), COUNT(*), SUM(t.amount), SUM(COALESCE(s.fraud_prob,0)), SUM(COALESCE(t.synthetic_fraud_label,0))
                          FROM transactions t LEFT JOIN fraud_scores s ON s.txn_id=t.txn_id GROUP BY t.txn_date, t.hour/4, t.merchant_category, COALESCE(s.risk_class,'UNSCORED')"""))
        c.execute(text("""INSERT INTO prob_hist (bin, n) SELECT CASE WHEN b>19 THEN 19 WHEN b<0 THEN 0 ELSE b END, SUM(n) FROM
                          (SELECT CAST(ROUND(fraud_prob*20 - 0.5) AS INTEGER) b, COUNT(*) n FROM fraud_scores GROUP BY 1) x GROUP BY 1"""))
        n = c.execute(text("SELECT COUNT(*) FROM txn_rollup")).scalar()
    return {"rollup_rows": n}


def add_event(txn_date: str, txn_month: str, hour: int, category: str, risk_class: str, amount: float, prob: float, label: int = 0) -> None:
    hb = hour // 4; p = dict(d=txn_date, h=hb, c=category, r=risk_class, m=txn_month, a=amount, p=prob, l=label)
    with get_engine().begin() as c:
        upd = c.execute(text("UPDATE txn_rollup SET n=n+1, amount=amount+:a, prob_sum=prob_sum+:p, labelled_fraud=labelled_fraud+:l WHERE txn_date=:d AND hour_bucket=:h AND merchant_category=:c AND risk_class=:r"), p)
        if upd.rowcount == 0: c.execute(text("INSERT INTO txn_rollup (txn_date,hour_bucket,merchant_category,risk_class,txn_month,n,amount,prob_sum,labelled_fraud) VALUES (:d,:h,:c,:r,:m,1,:a,:p,:l)"), p)
        b = min(max(int(prob * 20 - 0.5 + 0.5) if prob < 1 else 19, 0), 19)
        if c.execute(text("UPDATE prob_hist SET n=n+1 WHERE bin=:b"), {"b": b}).rowcount == 0: c.execute(text("INSERT INTO prob_hist (bin,n) VALUES (:b,1)"), {"b": b})
