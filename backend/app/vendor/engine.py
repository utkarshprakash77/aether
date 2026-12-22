"""Vendor spend intelligence. SQL does the aggregation; pandas/numpy does the statistics. All functions are pure reads."""
from __future__ import annotations
import numpy as np, pandas as pd
from ..db import query

SPIKE_Z = 3.5
INVOICE_Z = 3.0


def as_of_month() -> str:
    return query("SELECT MAX(invoice_month) m FROM invoices")[0]["m"]


def _where(frm: str | None, to: str | None, alias: str = "i") -> tuple[str, dict]:
    cl, p = [], {}
    if frm: cl.append(f"{alias}.invoice_month >= :frm"); p["frm"] = frm
    if to: cl.append(f"{alias}.invoice_month <= :to"); p["to"] = to
    return (" WHERE " + " AND ".join(cl)) if cl else "", p


def summary(frm=None, to=None) -> dict:
    w, p = _where(frm, to)
    r = query(f"SELECT COALESCE(SUM(amount),0) total, COUNT(*) invoices, COUNT(DISTINCT vendor_id) vendors FROM invoices i{w}", **p)[0]
    r["categories"] = query(f"SELECT COUNT(DISTINCT category) n FROM invoices i{w}", **p)[0]["n"]; r["as_of_month"] = as_of_month()
    return r


def top_vendors(n=10, frm=None, to=None) -> list[dict]:
    w, p = _where(frm, to)
    rows = query(f"""SELECT v.vendor_id, v.name, v.category, v.tier, SUM(i.amount) spend, COUNT(*) invoices FROM invoices i JOIN vendors v ON v.vendor_id=i.vendor_id{w}
                     GROUP BY v.vendor_id, v.name, v.category, v.tier ORDER BY spend DESC LIMIT {int(n)}""", **p)
    tot = summary(frm, to)["total"] or 1
    for r in rows: r["share"] = r["spend"] / tot
    return rows


def concentration(frm=None, to=None) -> dict:
    w, p = _where(frm, to)
    df = pd.DataFrame(query(f"SELECT v.vendor_id, v.name, v.category, SUM(i.amount) spend FROM invoices i JOIN vendors v ON v.vendor_id=i.vendor_id{w} GROUP BY 1,2,3", **p))
    if df.empty: return {}
    tot = df.spend.sum(); s = df.spend.sort_values(ascending=False) / tot
    hhi = float((s ** 2).sum())
    out = {"total": float(tot), "vendors": int(len(df)), "hhi": hhi, "top1_share": float(s.iloc[0]), "top5_share": float(s.iloc[:5].sum()), "top10_share": float(s.iloc[:10].sum()),
           "top20_share": float(s.iloc[:20].sum()), "vendors_for_80pct": int((s.cumsum() < .8).sum() + 1),
           "risk": "HIGH" if hhi > .25 else "MODERATE" if hhi > .15 else "LOW"}
    cats = []
    for cat, g in df.groupby("category"):
        sh = g.spend / g.spend.sum(); h = float((sh ** 2).sum()); top = g.loc[g.spend.idxmax()]
        cats.append({"category": cat, "vendors": int(len(g)), "spend": float(g.spend.sum()), "hhi": h, "top_vendor": top["name"], "top_vendor_share": float(top.spend / g.spend.sum()),
                     "risk": "HIGH" if h > .25 else "MODERATE" if h > .15 else "LOW"})
    out["by_category"] = sorted(cats, key=lambda x: -x["hhi"])
    out["lorenz"] = [{"vendor_pct": round((i + 1) / len(s) * 100, 1), "spend_pct": round(float(c) * 100, 2)} for i, c in enumerate(s.cumsum()) if i % max(1, len(s) // 40) == 0]
    return out


def category_spend(frm=None, to=None) -> list[dict]:
    w, p = _where(frm, to)
    rows = query(f"SELECT i.category, SUM(i.amount) spend, COUNT(*) invoices, COUNT(DISTINCT i.vendor_id) vendors FROM invoices i{w} GROUP BY i.category ORDER BY spend DESC", **p)
    tot = sum(r["spend"] for r in rows) or 1
    for r in rows: r["share"] = r["spend"] / tot
    return rows


def monthly(by: str | None = None, frm=None, to=None) -> pd.DataFrame:
    w, p = _where(frm, to); col = {"department": "i.department", "category": "i.category", None: None}[by]
    sel = f"i.invoice_month month, {col} grp," if col else "i.invoice_month month,"
    grp = f"i.invoice_month, {col}" if col else "i.invoice_month"
    df = pd.DataFrame(query(f"SELECT {sel} SUM(i.amount) spend, COUNT(*) invoices FROM invoices i{w} GROUP BY {grp} ORDER BY 1", **p))
    return df


def period_comparison(grain="month", by: str | None = None) -> list[dict]:
    col = "invoice_month" if grain == "month" else "invoice_quarter"; g = {"department": "department", "category": "category", None: None}[by]
    sel = f"{col} period, {g} grp," if g else f"{col} period,"
    df = pd.DataFrame(query(f"SELECT {sel} SUM(amount) spend FROM invoices GROUP BY {col}{', ' + g if g else ''} ORDER BY 1"))
    if df.empty: return []
    if g:
        df["prev"] = df.groupby("grp")["spend"].shift(1)
    else:
        df["prev"] = df["spend"].shift(1)
    df["change_pct"] = (df["spend"] / df["prev"] - 1) * 100
    return df.replace({np.nan: None}).to_dict("records")


def invoice_outliers(min_amount=10_000.0) -> list[dict]:
    """Single-invoice outliers vs the vendor's own invoice history (robust z on log amount, MAD floor 0.35)."""
    df = pd.DataFrame(query("SELECT i.invoice_id, i.invoice_number, i.vendor_id, v.name, v.category, i.invoice_month m, i.amount FROM invoices i JOIN vendors v ON v.vendor_id=i.vendor_id"))
    if df.empty: return []
    df["l"] = np.log(df.amount.clip(lower=.01)); g = df.groupby("vendor_id")["l"]
    med = g.transform("median"); mad = (df["l"] - med).abs().groupby(df["vendor_id"]).transform("median") * 1.4826
    df["z"] = (df["l"] - med) / mad.clip(lower=.35); df["baseline"] = np.exp(med); n = g.transform("count")
    hit = df[(df.z >= INVOICE_Z) & (df.amount >= min_amount) & (n >= 6)].sort_values("z", ascending=False)
    return [{"vendor_id": int(r.vendor_id), "vendor": r["name"], "category": r.category, "month": r.m, "invoice_id": int(r.invoice_id), "invoice_number": r.invoice_number,
             "amount": float(r.amount), "baseline_median": float(r.baseline), "robust_z": round(float(r.z), 2), "multiple_of_baseline": round(float(r.amount / r.baseline), 2)} for _, r in hit.iterrows()]


def anomalies(min_spend=20_000.0) -> list[dict]:
    """Vendor-month spend vs the vendor's own history using a robust (median/MAD) z-score on log spend; flags spikes and links invoice evidence."""
    df = pd.DataFrame(query("SELECT i.vendor_id, v.name, v.category, i.invoice_month m, SUM(i.amount) spend, COUNT(*) n FROM invoices i JOIN vendors v ON v.vendor_id=i.vendor_id GROUP BY 1,2,3,4"))
    out = []
    for (vid, name, cat), g in df.groupby(["vendor_id", "name", "category"]):
        if len(g) < 6: continue
        ls = np.log(g.spend.to_numpy()); med = np.median(ls); mad = np.median(np.abs(ls - med)) * 1.4826 or .35
        z = (ls - med) / max(mad, .35)
        for (_, row), zz in zip(g.iterrows(), z):
            if zz >= SPIKE_Z and row.spend >= min_spend:
                top = query("SELECT invoice_id, invoice_number, amount FROM invoices WHERE vendor_id=:v AND invoice_month=:m ORDER BY amount DESC LIMIT 3", v=int(vid), m=row.m)
                out.append({"vendor_id": int(vid), "vendor": name, "category": cat, "month": row.m, "spend": float(row.spend), "baseline_median": float(np.exp(med)), "robust_z": round(float(zz), 2),
                            "multiple_of_baseline": round(float(row.spend / np.exp(med)), 2), "evidence_invoices": top})
    return sorted(out, key=lambda x: -x["robust_z"])


def duplicates() -> dict:
    """Exact: same vendor + invoice number. Probable: same vendor + amount (±0.01) within 7 days under different numbers."""
    exact = pd.DataFrame(query("""SELECT i.* FROM invoices i JOIN (SELECT vendor_id, invoice_number FROM invoices GROUP BY 1,2 HAVING COUNT(*)>1) d
                                  ON d.vendor_id=i.vendor_id AND d.invoice_number=i.invoice_number ORDER BY i.vendor_id, i.invoice_number, i.invoice_id"""))
    cand = pd.DataFrame(query("""SELECT i.* FROM invoices i JOIN (SELECT vendor_id, amount FROM invoices GROUP BY 1,2 HAVING COUNT(*)>1) d
                                 ON d.vendor_id=i.vendor_id AND d.amount=i.amount ORDER BY i.vendor_id, i.amount, i.invoice_date"""))
    ex_pairs = []
    if not exact.empty:
        for (v, num), g in exact.groupby(["vendor_id", "invoice_number"]):
            ex_pairs.append({"type": "EXACT", "vendor_id": int(v), "invoice_number": num, "amount": float(g.amount.iloc[0]), "invoice_ids": g.invoice_id.astype(int).tolist(), "exposure": float(g.amount.iloc[1:].sum())})
    prob = []
    if not cand.empty:
        cand["d"] = pd.to_datetime(cand.invoice_date)
        for (v, a), g in cand.groupby(["vendor_id", "amount"]):
            g = g.sort_values("d")
            for i in range(1, len(g)):
                a_, b_ = g.iloc[i - 1], g.iloc[i]
                if a_.invoice_number != b_.invoice_number and (b_.d - a_.d).days <= 7:
                    prob.append({"type": "PROBABLE", "vendor_id": int(v), "amount": float(a), "invoice_ids": [int(a_.invoice_id), int(b_.invoice_id)],
                                 "invoice_numbers": [a_.invoice_number, b_.invoice_number], "days_apart": int((b_.d - a_.d).days), "exposure": float(a)})
    names = {r["vendor_id"]: r["name"] for r in query("SELECT vendor_id, name FROM vendors")}
    for r in ex_pairs + prob: r["vendor"] = names.get(r["vendor_id"])
    return {"exact": ex_pairs, "probable": prob, "total_exposure": float(sum(r["exposure"] for r in ex_pairs + prob))}


def performance() -> list[dict]:
    rows = query("""SELECT v.vendor_id, v.name, v.category, v.tier, COUNT(*) invoices, SUM(i.amount) spend,
                    AVG(CASE WHEN i.delivery_delay_days<=3 THEN 1.0 ELSE 0.0 END) on_time_rate, AVG(i.quality_defect*1.0) defect_rate, AVG(i.payment_days_late*1.0) avg_pay_late
                    FROM invoices i JOIN vendors v ON v.vendor_id=i.vendor_id GROUP BY 1,2,3,4""")
    for r in rows: r["score"] = round(100 * (.5 * r["on_time_rate"] + .5 * (1 - min(r["defect_rate"] * 5, 1))), 1)
    return sorted(rows, key=lambda r: r["score"])


def inefficiencies() -> dict:
    tot = summary(); no_po = query("SELECT COALESCE(SUM(amount),0) s, COUNT(*) n FROM invoices WHERE po_number IS NULL")[0]
    by_vendor = query("""SELECT v.vendor_id, v.name, COUNT(*) n, SUM(i.amount) spend, SUM(CASE WHEN i.po_number IS NULL THEN i.amount ELSE 0 END) no_po_spend,
                         AVG(CASE WHEN i.po_number IS NULL THEN 1.0 ELSE 0.0 END) no_po_rate FROM invoices i JOIN vendors v ON v.vendor_id=i.vendor_id GROUP BY 1,2 HAVING COUNT(*)>=8""")
    worst = sorted(by_vendor, key=lambda r: -r["no_po_spend"])[:10]
    frag = []
    cv = pd.DataFrame(query("SELECT i.category, i.vendor_id, SUM(i.amount) spend FROM invoices i GROUP BY 1,2"))
    for cat, g in cv.groupby("category"):
        g = g.sort_values("spend", ascending=False); share = g.spend / g.spend.sum(); tail = share[share < .01]
        frag.append({"category": cat, "vendors": int(len(g)), "tail_vendors": int(len(tail)), "tail_spend_share": float(tail.sum()), "consolidation_candidate": bool(len(tail) >= 10)})
    late = query("SELECT AVG(CASE WHEN payment_days_late>0 THEN 1.0 ELSE 0.0 END) r FROM invoices")[0]["r"]
    return {"maverick_spend": {"amount": float(no_po["s"]), "invoices": int(no_po["n"]), "share_of_spend": float(no_po["s"] / (tot["total"] or 1))}, "worst_no_po_vendors": worst,
            "tail_fragmentation": sorted(frag, key=lambda x: -x["tail_vendors"]), "late_payment_rate": float(late or 0)}
