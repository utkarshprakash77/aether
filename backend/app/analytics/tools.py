"""Approved analytical operations. These are the ONLY way the analytics agent reads data: closed set, Pydantic-validated arguments,
parameterised SQL written by us. There is no code path that executes LLM-authored SQL."""
from __future__ import annotations
from typing import Any, Literal
import numpy as np, pandas as pd
from pydantic import BaseModel, Field
from ..agents.tools import tool
from ..db import query, scalar
from ..vendor import engine as V
from .. import metrics as M

AG = ["analytics"]


class Period(BaseModel):
    kind: Literal["all", "last_month", "last_quarter", "last_n_months", "ytd"] = "all"; n: int = Field(3, ge=1, le=36)


def _shift(ym: str, k: int) -> str:
    y, m = map(int, ym.split("-")); i = y * 12 + (m - 1) + k; return f"{i // 12:04d}-{i % 12 + 1:02d}"


def resolve(p: Period, as_of: str) -> tuple[str | None, str | None, str]:
    if p.kind == "all": return None, None, f"entire dataset (through {as_of})"
    if p.kind == "last_month": return as_of, as_of, f"latest month {as_of}"
    if p.kind == "last_n_months": f = _shift(as_of, -(p.n - 1)); return f, as_of, f"last {p.n} months {f}..{as_of}"
    if p.kind == "ytd": f = as_of[:4] + "-01"; return f, as_of, f"year to date {f}..{as_of}"
    y, m = int(as_of[:4]), int(as_of[5:]); q_end = as_of if m % 3 == 0 else _shift(as_of, -(m % 3))
    f = _shift(q_end, -2); return f, q_end, f"last full quarter {f}..{q_end} (relative to data end {as_of})"


class Chart(BaseModel):
    type: Literal["bar", "line", "pie", "heatmap", "area"]; x: str; series: list[str]; stacked: bool = False


class ToolResult(BaseModel):
    tool: str; title: str; period: str = ""; columns: list[str]; rows: list[dict]; chart: Chart | None = None; metrics: dict[str, Any] = {}
    citations: list[dict] = []; notes: list[str] = []


def _txn_asof() -> str: return scalar("SELECT MAX(txn_month) FROM txn_rollup")
def _cite(source, desc, filters, n, ids): return {"source": source, "aggregation": desc, "filters": filters, "rows_aggregated": n, "sample_record_ids": ids}


class TopVendorsArgs(BaseModel): n: int = Field(10, ge=1, le=50); period: Period = Period()
@tool("top_vendors", TopVendorsArgs, AG)
def top_vendors(ctx, a: TopVendorsArgs):
    """Vendors ranked by total expenditure."""
    f, t, label = resolve(a.period, V.as_of_month()); rows = V.top_vendors(a.n, f, t); s = V.summary(f, t)
    ids = [r["invoice_id"] for r in query("SELECT invoice_id FROM invoices WHERE (:f IS NULL OR invoice_month>=:f) AND (:t IS NULL OR invoice_month<=:t) ORDER BY amount DESC LIMIT 5", f=f, t=t)]
    return ToolResult(tool="top_vendors", title=f"Top {a.n} vendors by spend", period=label, columns=["vendor_id", "name", "category", "tier", "spend", "invoices", "share"], rows=rows,
                      chart=Chart(type="bar", x="name", series=["spend"]), metrics={"total_spend": s["total"], "top_n_spend": sum(r["spend"] for r in rows), "top_n_share": sum(r["share"] for r in rows), "vendors_in_period": s["vendors"]},
                      citations=[_cite("invoices ⨝ vendors", "SUM(amount) GROUP BY vendor", {"invoice_month": [f, t]}, s["invoices"], ids)])


class PeriodArgs(BaseModel): period: Period = Period()
@tool("flagged_rate", PeriodArgs, AG)
def flagged_rate(ctx, a: PeriodArgs):
    """Share of transactions flagged HIGH/CRITICAL (alerts) and MEDIUM+ (suspicious) by month."""
    f, t, label = resolve(a.period, _txn_asof())
    rows = query("""SELECT txn_month month, SUM(n) total, SUM(CASE WHEN risk_class IN ('HIGH','CRITICAL') THEN n ELSE 0 END) flagged, SUM(CASE WHEN risk_class NOT IN ('LOW','UNSCORED') THEN n ELSE 0 END) suspicious
                    FROM txn_rollup WHERE (:f IS NULL OR txn_month>=:f) AND (:t IS NULL OR txn_month<=:t) GROUP BY 1 ORDER BY 1""", f=f, t=t)
    for r in rows: r["flagged_pct"] = 100 * r["flagged"] / r["total"]; r["suspicious_pct"] = 100 * r["suspicious"] / r["total"]
    tot = sum(r["total"] for r in rows) or 1; fl = sum(r["flagged"] for r in rows); su = sum(r["suspicious"] for r in rows)
    ids = [r["txn_id"] for r in query("SELECT s.txn_id FROM fraud_scores s JOIN transactions t ON t.txn_id=s.txn_id WHERE s.risk_class IN ('HIGH','CRITICAL') AND (:f IS NULL OR t.txn_month>=:f) AND (:t IS NULL OR t.txn_month<=:t) ORDER BY s.fraud_prob DESC LIMIT 5", f=f, t=t)]
    return ToolResult(tool="flagged_rate", title="Flagged / suspicious transaction rate", period=label, columns=["month", "total", "flagged", "suspicious", "flagged_pct", "suspicious_pct"], rows=rows,
                      chart=Chart(type="bar", x="month", series=["flagged_pct", "suspicious_pct"]), metrics={"transactions": tot, "flagged": fl, "flagged_pct": 100 * fl / tot, "suspicious": su, "suspicious_pct": 100 * su / tot},
                      citations=[_cite("transactions ⨝ fraud_scores", "COUNT by risk_class per month", {"txn_month": [f, t]}, tot, ids)], notes=["flagged = HIGH+CRITICAL; suspicious = MEDIUM+HIGH+CRITICAL"])


@tool("category_growth", PeriodArgs, AG)
def category_growth(ctx, a: PeriodArgs):
    """Transaction-category spend growth: latest complete period vs the average of the preceding 3 periods; flags unusual growth (robust z across categories)."""
    asof = _txn_asof(); f, t, label = resolve(a.period if a.period.kind != "all" else Period(kind="last_month"), asof)
    n = 1 if a.period.kind in ("all", "last_month") else (3 if a.period.kind == "last_quarter" else a.period.n)
    base_to = _shift(f, -1); base_from = _shift(f, -3 * n)
    cur = pd.DataFrame(query("SELECT merchant_category c, SUM(amount) v, SUM(n) n FROM txn_rollup WHERE txn_month>=:f AND txn_month<=:t GROUP BY 1", f=f, t=t)).set_index("c")
    base = pd.DataFrame(query("SELECT merchant_category c, SUM(amount) v FROM txn_rollup WHERE txn_month>=:f AND txn_month<=:t GROUP BY 1", f=base_from, t=base_to)).set_index("c")
    df = cur.join(base, rsuffix="_base", how="inner")
    df["base_avg"] = df["v_base"] / 3          # baseline window = the 3n months before the current n-month window, i.e. 3 windows -> mean per window
    df["growth_pct"] = (df["v"] / df["base_avg"] - 1) * 100; g = df["growth_pct"]; med = g.median(); mad = (g - med).abs().median() * 1.4826 or 1.0
    df["robust_z"] = (g - med) / max(mad, 3.0); df["unusual"] = (df["robust_z"] >= 2.5) & (g > 25)
    out = df.reset_index().rename(columns={"c": "category", "v": "spend", "n": "transactions"}).sort_values("growth_pct", ascending=False)
    rows = out[["category", "spend", "base_avg", "growth_pct", "robust_z", "unusual", "transactions"]].round(2).to_dict("records")
    return ToolResult(tool="category_growth", title="Transaction category growth vs trailing baseline", period=f"{f}..{t} vs mean of 3 prior windows ({base_from}..{base_to})", columns=list(rows[0].keys()) if rows else [], rows=rows,
                      chart=Chart(type="bar", x="category", series=["growth_pct"]), metrics={"unusual_categories": int(out["unusual"].sum()), "median_growth_pct": float(med)},
                      citations=[_cite("transactions", "SUM(amount) per merchant_category, current vs baseline windows", {"current": [f, t], "baseline": [base_from, base_to]}, int(cur["n"].sum()), [])])


@tool("analyze_vendor_anomalies", PeriodArgs, AG)
def vendor_anoms(ctx, a: PeriodArgs):
    """Vendors with abnormal invoices (robust z vs the vendor's own history)."""
    f, t, label = resolve(a.period, V.as_of_month()); rows = [r for r in V.invoice_outliers() if (not f or r["month"] >= f) and (not t or r["month"] <= t)][:25]
    return ToolResult(tool="analyze_vendor_anomalies", title="Abnormal vendor invoices", period=label, columns=["vendor", "category", "month", "invoice_number", "amount", "baseline_median", "multiple_of_baseline", "robust_z"], rows=rows,
                      chart=Chart(type="bar", x="vendor", series=["multiple_of_baseline"]), metrics={"flagged_invoices": len(rows), "flagged_value": sum(r["amount"] for r in rows)},
                      citations=[_cite("invoices", "robust z of log(amount) vs vendor median/MAD; z>=3.0, amount>=10k", {"invoice_month": [f, t]}, len(rows), [r["invoice_id"] for r in rows[:5]])])


class TrendArgs(BaseModel): period: Period = Period(kind="last_quarter"); grain: Literal["week", "month"] = "week"
@tool("fraud_trend", TrendArgs, AG)
def fraud_trend(ctx, a: TrendArgs):
    """Fraud alert trend (weekly or monthly) with the class mix and the top categories among alerts."""
    f, t, label = resolve(a.period, _txn_asof())
    df = pd.DataFrame(query("""SELECT txn_date d, MIN(txn_month) m, SUM(n) total, SUM(CASE WHEN risk_class IN ('HIGH','CRITICAL') THEN n ELSE 0 END) flagged, SUM(CASE WHEN risk_class='CRITICAL' THEN n ELSE 0 END) critical,
                    SUM(CASE WHEN risk_class IN ('HIGH','CRITICAL') THEN amount ELSE 0 END) flagged_value FROM txn_rollup
                    WHERE (:f IS NULL OR txn_month>=:f) AND (:t IS NULL OR txn_month<=:t) GROUP BY txn_date ORDER BY 1""", f=f, t=t))
    if df.empty: return ToolResult(tool="fraud_trend", title="Fraud trend", period=label, columns=[], rows=[], notes=["no data in period"])
    df["bucket"] = pd.to_datetime(df.d).dt.to_period("W-SUN").dt.start_time.dt.strftime("%Y-%m-%d") if a.grain == "week" else df.m
    g = df.groupby("bucket")[["total", "flagged", "critical", "flagged_value"]].sum().reset_index(); g["flagged_pct"] = 100 * g.flagged / g.total
    cats = query("""SELECT merchant_category category, SUM(n) alerts FROM txn_rollup WHERE risk_class IN ('HIGH','CRITICAL')
                    AND (:f IS NULL OR txn_month>=:f) AND (:t IS NULL OR txn_month<=:t) GROUP BY 1 ORDER BY 2 DESC LIMIT 3""", f=f, t=t)
    first, last = g.flagged_pct.iloc[: max(1, len(g) // 2)].mean(), g.flagged_pct.iloc[len(g) // 2:].mean()
    ids = [r["txn_id"] for r in query("SELECT s.txn_id FROM fraud_scores s JOIN transactions t ON t.txn_id=s.txn_id WHERE s.risk_class='CRITICAL' AND (:f IS NULL OR t.txn_month>=:f) AND (:t IS NULL OR t.txn_month<=:t) ORDER BY s.fraud_prob DESC LIMIT 5", f=f, t=t)]
    return ToolResult(tool="fraud_trend", title=f"Fraud alert trend ({a.grain}ly)", period=label, columns=["bucket", "total", "flagged", "critical", "flagged_value", "flagged_pct"], rows=g.round(3).to_dict("records"),
                      chart=Chart(type="line", x="bucket", series=["flagged_pct"]), metrics={"alerts": int(g.flagged.sum()), "critical": int(g.critical.sum()), "alert_value": float(g.flagged_value.sum()),
                      "first_half_flagged_pct": float(first), "second_half_flagged_pct": float(last), "top_alert_categories": ", ".join(f"{c['category']} ({c['alerts']})" for c in cats)},
                      citations=[_cite("transactions ⨝ fraud_scores", f"COUNT alerts per {a.grain}", {"txn_month": [f, t]}, int(g.total.sum()), ids)])


class DeptArgs(BaseModel): months: int = Field(6, ge=2, le=24)
@tool("department_monthly", DeptArgs, AG)
def dept_monthly(ctx, a: DeptArgs):
    """Monthly vendor spend by department."""
    asof = V.as_of_month(); f = _shift(asof, -(a.months - 1)); df = V.monthly("department", f, asof)
    piv = df.pivot_table(index="month", columns="grp", values="spend", aggfunc="sum").fillna(0).round(2); rows = [{"month": m, **r} for m, r in piv.to_dict("index").items()]
    tot = piv.sum().sort_values(ascending=False)
    return ToolResult(tool="department_monthly", title="Monthly spend by department", period=f"{f}..{asof}", columns=["month", *piv.columns], rows=rows,
                      chart=Chart(type="line", x="month", series=list(tot.index[:6])), metrics={"total": float(tot.sum()), "largest_department": tot.index[0], "largest_department_spend": float(tot.iloc[0])},
                      citations=[_cite("invoices", "SUM(amount) GROUP BY month, department", {"invoice_month": [f, asof]}, int(df.invoices.sum()), [])])


@tool("spend_by_category", PeriodArgs, AG)
def spend_cat(ctx, a: PeriodArgs):
    """Vendor spend by procurement category."""
    f, t, label = resolve(a.period, V.as_of_month()); rows = V.category_spend(f, t)
    return ToolResult(tool="spend_by_category", title="Spend by category", period=label, columns=["category", "spend", "invoices", "vendors", "share"], rows=rows, chart=Chart(type="pie", x="category", series=["spend"]),
                      metrics={"total": sum(r["spend"] for r in rows), "categories": len(rows)}, citations=[_cite("invoices", "SUM(amount) GROUP BY category", {"invoice_month": [f, t]}, sum(r["invoices"] for r in rows), [])])


@tool("analyze_vendor_concentration", PeriodArgs, AG)
def vendor_conc(ctx, a: PeriodArgs):
    """Vendor concentration (HHI, top-N shares)."""
    f, t, label = resolve(a.period, V.as_of_month()); c = V.concentration(f, t)
    rows = [{k: r[k] for k in ("category", "vendors", "spend", "hhi", "top_vendor", "top_vendor_share", "risk")} for r in c["by_category"]]
    return ToolResult(tool="analyze_vendor_concentration", title="Vendor concentration", period=label, columns=list(rows[0].keys()), rows=rows, chart=Chart(type="bar", x="category", series=["hhi"]),
                      metrics={k: c[k] for k in ("hhi", "top1_share", "top5_share", "top10_share", "vendors_for_80pct", "risk")}, citations=[_cite("invoices ⨝ vendors", "HHI = Σ share² over vendors", {"invoice_month": [f, t]}, c["vendors"], [])])


@tool("duplicate_invoices", PeriodArgs, AG)
def dup_inv(ctx, a: PeriodArgs):
    """Exact and probable duplicate invoices."""
    d = V.duplicates(); rows = sorted(d["exact"] + d["probable"], key=lambda r: -r["exposure"])[:30]
    rows = [{"type": r["type"], "vendor": r["vendor"], "invoice_numbers": ", ".join(r.get("invoice_numbers") or [r.get("invoice_number", "")]), "amount": r["amount"], "exposure": r["exposure"]} for r in rows]
    return ToolResult(tool="duplicate_invoices", title="Duplicate invoice candidates", columns=["type", "vendor", "invoice_numbers", "amount", "exposure"], rows=rows, chart=Chart(type="bar", x="vendor", series=["exposure"]),
                      metrics={"exact_sets": len(d["exact"]), "probable_pairs": len(d["probable"]), "total_exposure": d["total_exposure"]},
                      citations=[_cite("invoices", "exact: same vendor+invoice_number; probable: same vendor+amount within 7 days", {}, len(d["exact"]) + len(d["probable"]), [i for r in (d["exact"] + d["probable"])[:3] for i in r["invoice_ids"]])])


@tool("model_performance", PeriodArgs, AG)
def model_perf(ctx, a: PeriodArgs):
    """Fraud model metrics on the held-out chronological test window."""
    m = M.model_detail()
    if not m: return ToolResult(tool="model_performance", title="Model performance", columns=[], rows=[], notes=["no trained model"])
    t = m["metrics"]["test"]; cm = t["confusion_matrix"]
    return ToolResult(tool="model_performance", title=f"Fraud model {m['version']} — held-out test window", columns=["metric", "value"], rows=[{"metric": k, "value": round(t[k], 4)} for k in ("precision", "recall", "f1", "roc_auc", "pr_auc", "brier")],
                      chart=Chart(type="bar", x="metric", series=["value"]), metrics={**{k: t[k] for k in ("precision", "recall", "f1", "roc_auc")}, **cm}, citations=[_cite("model_registry", "metrics computed at training on chronological test split", {"version": m["version"]}, t["n"], [])])


TOOL_NAMES = ["top_vendors", "flagged_rate", "category_growth", "analyze_vendor_anomalies", "fraud_trend", "department_monthly", "spend_by_category", "analyze_vendor_concentration", "duplicate_invoices", "model_performance"]
