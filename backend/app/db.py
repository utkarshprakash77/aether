"""Schema + helpers. SQLAlchemy Core so the same code runs on SQLite (default) and PostgreSQL."""
from __future__ import annotations
import json
from datetime import datetime, timezone
from functools import lru_cache
from typing import Any, Iterable
import sqlalchemy as sa
from sqlalchemy import (Column, DateTime, Float, ForeignKey, Index, Integer, MetaData, String, Table, Text, text, event)
from .config import get_settings

md = MetaData()
S = String
def _t(name, *cols, **kw): return Table(name, md, *cols, **kw)

users = _t("users", Column("id", Integer, primary_key=True, autoincrement=True), Column("username", S(64), unique=True, nullable=False),
           Column("password_hash", S(128), nullable=False), Column("role", S(32), nullable=False), Column("active", Integer, default=1))
customers = _t("customers", Column("customer_id", Integer, primary_key=True, autoincrement=False), Column("account_number", S(16)), Column("card_last4", S(4)),
               Column("home_country", S(2)), Column("segment", S(16)), Column("account_age_days", Integer), Column("credit_limit", Float))
transactions = _t("transactions", Column("txn_id", S(20), primary_key=True), Column("customer_id", Integer, index=True), Column("ts", DateTime, index=True),
                  Column("txn_date", S(10), index=True), Column("txn_month", S(7)), Column("hour", Integer), Column("dow", Integer),
                  Column("amount", Float), Column("merchant_id", S(12)), Column("merchant_category", S(24), index=True), Column("country", S(2)),
                  Column("channel", S(8)), Column("device_id", Integer), Column("device_rooted", Integer), Column("account_number", S(16)),
                  Column("card_last4", S(4)), Column("synthetic_fraud_label", Integer))
fraud_scores = _t("fraud_scores", Column("txn_id", S(20), primary_key=True), Column("fraud_prob", Float, index=True), Column("risk_class", S(10), index=True),
                  Column("anomaly_score", Float), Column("confidence", Float), Column("indicators", Text), Column("recommended_action", S(120)),
                  Column("model_version", S(40)), Column("scored_at", DateTime))
cases = _t("cases", Column("case_id", Integer, primary_key=True, autoincrement=True), Column("txn_id", S(20), index=True), Column("status", S(24)),
           Column("priority", S(10)), Column("workflow_id", S(40)), Column("assigned_to", S(64)), Column("created_at", DateTime), Column("updated_at", DateTime))
vendors = _t("vendors", Column("vendor_id", Integer, primary_key=True, autoincrement=False), Column("name", S(80)), Column("category", S(32), index=True),
             Column("country", S(2)), Column("tier", S(8)), Column("department", S(32)), Column("payment_terms_days", Integer), Column("onboarded", S(10)))
invoices = _t("invoices", Column("invoice_id", Integer, primary_key=True, autoincrement=False), Column("vendor_id", Integer, ForeignKey("vendors.vendor_id"), index=True),
              Column("invoice_number", S(24)), Column("po_number", S(20)), Column("amount", Float), Column("invoice_date", S(10), index=True),
              Column("invoice_month", S(7), index=True), Column("invoice_quarter", S(7)), Column("department", S(32), index=True), Column("category", S(32)),
              Column("delivery_delay_days", Integer), Column("payment_days_late", Integer), Column("quality_defect", Integer))
pipeline_runs = _t("pipeline_runs", Column("run_id", S(40), primary_key=True), Column("kind", S(12)), Column("dataset", S(200)), Column("status", S(24)),
                   Column("started_at", DateTime), Column("finished_at", DateTime), Column("rows_in", Integer, default=0), Column("rows_valid", Integer, default=0),
                   Column("rows_rejected", Integer, default=0), Column("rows_duplicates", Integer, default=0), Column("rows_scored", Integer, default=0),
                   Column("rows_stored", Integer, default=0), Column("chunks_total", Integer, default=0), Column("chunks_done", Integer, default=0),
                   Column("retries", Integer, default=0), Column("checkpoint", Text), Column("stage_timings", Text), Column("quality", Text),
                   Column("throughput_rps", Float), Column("latency_ms_p50", Float), Column("latency_ms_p95", Float), Column("error", Text))
rejected_records = _t("rejected_records", Column("id", Integer, primary_key=True, autoincrement=True), Column("run_id", S(40), index=True), Column("reason", S(60)), Column("payload", Text))
model_registry = _t("model_registry", Column("version", S(40), primary_key=True), Column("trained_at", DateTime), Column("metrics", Text), Column("thresholds", Text),
                    Column("params", Text), Column("artifact_path", S(300)), Column("active", Integer))
agent_runs = _t("agent_runs", Column("workflow_id", S(40), primary_key=True), Column("kind", S(24), index=True), Column("status", S(24)), Column("input", Text),
                Column("result", Text), Column("created_by", S(64)), Column("started_at", DateTime), Column("finished_at", DateTime))
agent_events = _t("agent_events", Column("event_id", Integer, primary_key=True, autoincrement=True), Column("workflow_id", S(40), index=True), Column("agent", S(40), index=True),
                  Column("event_type", S(16)), Column("tool", S(60)), Column("input", Text), Column("output_summary", Text), Column("status", S(12)),
                  Column("duration_ms", Float), Column("ts", DateTime))
workflow_checkpoints = _t("workflow_checkpoints", Column("id", Integer, primary_key=True, autoincrement=True), Column("workflow_id", S(40), index=True),
                          Column("seq", Integer), Column("node", S(40)), Column("state", Text), Column("ts", DateTime))
approvals = _t("approvals", Column("approval_id", Integer, primary_key=True, autoincrement=True), Column("workflow_id", S(40), index=True), Column("action", S(60)),
               Column("payload", Text), Column("status", S(12), index=True), Column("requires_role", S(32)), Column("requested_by", S(64)), Column("requested_at", DateTime),
               Column("decided_by", S(64)), Column("decided_at", DateTime), Column("comment", Text))
reports = _t("reports", Column("report_id", Integer, primary_key=True, autoincrement=True), Column("kind", S(24)), Column("title", S(200)), Column("body_md", Text),
             Column("params", Text), Column("created_by", S(64)), Column("created_at", DateTime), Column("workflow_id", S(40)))
analytics_queries = _t("analytics_queries", Column("query_id", S(40), primary_key=True), Column("username", S(64)), Column("question", Text), Column("plan", Text),
                       Column("result", Text), Column("planner", S(16)), Column("duration_ms", Float), Column("created_at", DateTime))
audit_log = _t("audit_log", Column("id", Integer, primary_key=True, autoincrement=True), Column("ts", DateTime), Column("actor", S(64)), Column("role", S(32)),
               Column("action", S(60)), Column("resource", S(200)), Column("detail", Text), Column("prev_hash", S(64)), Column("hash", S(64)))
txn_rollup = _t("txn_rollup", Column("txn_date", S(10), primary_key=True), Column("hour_bucket", Integer, primary_key=True), Column("merchant_category", S(24), primary_key=True),
                Column("risk_class", S(10), primary_key=True), Column("txn_month", S(7), index=True), Column("n", Integer), Column("amount", Float), Column("prob_sum", Float), Column("labelled_fraud", Integer))
prob_hist = _t("prob_hist", Column("bin", Integer, primary_key=True), Column("n", Integer))
Index("ix_txn_cust_ts", transactions.c.customer_id, transactions.c.ts)
Index("ix_txn_month_cat", transactions.c.txn_month, transactions.c.merchant_category)
Index("ix_inv_month_vendor", invoices.c.invoice_month, invoices.c.vendor_id)

def utcnow() -> datetime: return datetime.now(timezone.utc).replace(tzinfo=None)
def jdump(o: Any) -> str: return json.dumps(o, default=str, separators=(",", ":"))
def jload(s: str | None, default=None):
    return json.loads(s) if s else default


@lru_cache
def get_engine() -> sa.Engine:
    url = get_settings().database_url
    kw: dict[str, Any] = {"pool_pre_ping": True}
    if url.startswith("sqlite"):
        kw["connect_args"] = {"check_same_thread": False, "timeout": 60}
    eng = sa.create_engine(url, **kw)
    if url.startswith("sqlite"):
        @event.listens_for(eng, "connect")
        def _pragmas(dbapi, _):
            cur = dbapi.cursor(); cur.execute("PRAGMA journal_mode=WAL"); cur.execute("PRAGMA synchronous=NORMAL")
            cur.execute("PRAGMA cache_size=-200000"); cur.close()
    return eng


def init_db() -> None:
    url = get_settings().database_url
    if url.startswith("sqlite:///"):
        from pathlib import Path
        Path(url.replace("sqlite:///", "")).parent.mkdir(parents=True, exist_ok=True)
    md.create_all(get_engine())


def reset_engine() -> None:
    get_engine.cache_clear()


def query(sql: str, **params) -> list[dict]:
    with get_engine().connect() as c:
        return [dict(r._mapping) for r in c.execute(text(sql), params)]


def scalar(sql: str, **params):
    with get_engine().connect() as c:
        return c.execute(text(sql), params).scalar()


def execute(sql: str, **params) -> None:
    with get_engine().begin() as c:
        c.execute(text(sql), params)


def insert_ignore(conn, table: Table, rows: Iterable[dict]) -> None:
    """Idempotent bulk insert (re-running a chunk never duplicates rows)."""
    rows = list(rows)
    if not rows: return
    d = conn.dialect.name
    if d == "sqlite":
        conn.execute(table.insert().prefix_with("OR IGNORE"), rows)
    elif d == "postgresql":
        from sqlalchemy.dialects.postgresql import insert as pg_insert
        conn.execute(pg_insert(table).on_conflict_do_nothing(), rows)
    else:
        conn.execute(table.insert(), rows)


def insert_df_ignore(conn, table: Table, df) -> int:
    """Bulk idempotent insert of a DataFrame. SQLite fast path uses the driver's executemany with positional tuples (no per-row ORM/Core overhead);
    other dialects use SQLAlchemy's batched insert (on PostgreSQL: INSERT .. ON CONFLICT DO NOTHING)."""
    import pandas as pd
    cols = [c.name for c in table.columns if c.name in df.columns]; d = df[cols].copy()
    if conn.dialect.name == "sqlite":
        for c in cols:
            if str(d[c].dtype).startswith("datetime"): d[c] = d[c].dt.strftime("%Y-%m-%d %H:%M:%S.%f")
        d = d.astype(object).where(d.notna(), None)
        sql = f"INSERT OR IGNORE INTO {table.name} ({','.join(cols)}) VALUES ({','.join('?' * len(cols))})"
        conn.exec_driver_sql(sql, list(d.itertuples(index=False, name=None))); return len(d)
    for c in cols:
        if str(d[c].dtype).startswith("datetime"): d[c] = d[c].dt.to_pydatetime()
    rows = d.astype(object).where(d.notna(), None).to_dict("records"); insert_ignore(conn, table, rows); return len(rows)
