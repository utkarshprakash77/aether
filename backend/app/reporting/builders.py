"""Markdown report builders. Every figure is read from the DB / workflow state at build time."""
from __future__ import annotations
from .. import metrics as M
from ..db import query, jload
from ..vendor import engine as V

def _usd(x) -> str: return f"${x:,.2f}" if x is not None else "n/a"
def _pct(x) -> str: return f"{x*100:.2f}%" if x is not None else "n/a"


def fraud_investigation(state: dict) -> tuple[str, str]:
    t, intel, fr, risk, dec, ap = (state.get(k) or {} for k in ("txn", "intel", "fraud", "risk", "decision", "approval"))
    title = f"Fraud investigation — {t.get('txn_id', '?')}"
    L = [f"# {title}", "", f"*Workflow `{state['workflow_id']}` · initiated by `{state.get('user')}` · status: **{'FAILED' if state.get('failed') else dec.get('disposition', 'n/a')}***", ""]
    if state.get("failed"):
        L += ["## Failure", *[f"- {e}" for e in state.get("errors", [])], "", "_Downstream agents were skipped. No automated action was taken._"]
        return title, "\n".join(L)
    L += ["## Transaction", f"- Amount **{_usd(t.get('amount'))}** · {t.get('merchant_category')} · {t.get('channel')} · {t.get('country')} · {t.get('ts')}",
          f"- Customer `{t.get('customer_id')}` (account {t.get('account_number', '')[-4:].rjust(12, '*')})", "",
          "## Transaction intelligence", intel.get("summary", ""), *[f"- ({p['severity']}) {p['kind']}: {p['detail']}" for p in intel.get("patterns", [])], "",
          "## Fraud assessment (model-grounded)", f"- Fraud probability **{_pct(fr.get('fraud_probability'))}** → class **{fr.get('risk_class')}** (model `{fr.get('model_version')}`)",
          f"- Confidence {fr.get('confidence'):.2f} / uncertainty {fr.get('uncertainty'):.2f} — evidence-agreement heuristic, not a calibrated probability",
          f"- Recommended: {fr.get('recommended_action')}", "", "**Triggered indicators**", *([f"- `{i['rule']}` — {i['description']}" for i in fr.get("triggered_indicators", [])] or ["- none"]), "",
          "**Top SHAP drivers (log-odds)**", "| feature | value | SHAP | effect |", "|---|---|---|---|",
          *[f"| {s['feature']} | {s['value']:.3g} | {s['shap']:+.3f} | {s['direction']} |" for s in fr.get("shap_top", [])], "", f"> {fr.get('narrative')}  _(narrative source: {fr.get('narrative_source')})_", "",
          "## Risk context", f"- Customer risk level **{risk.get('customer_risk_level')}** · alerts in prior 30d: {risk.get('alerts_30d')} · max prior prob {_pct(risk.get('max_prob_30d'))}",
          f"- Cluster signals (±24h): {risk.get('cluster')}", *[f"- {r}" for r in risk.get("rationale", [])], "",
          "## Decision & approvals", f"- Disposition **{dec.get('disposition')}**, priority **{dec.get('priority')}**, case #{dec.get('case_id')}"]
    for a in dec.get("proposed_actions", []): L.append(f"- Proposed: `{a['action']}` ({'requires ' + a['requires'] + ' approval' if a['sensitive'] else 'auto'}) — {a['detail']}")
    for aid, r in (ap.get("resolutions") or {}).items(): L.append(f"- Approval #{aid}: **{r['status']}** by `{r.get('by')}` — {r.get('comment') or 'no comment'}")
    L += ["", "_Approved actions are recorded in the case file; execution against external systems is simulated in this environment._"]
    return title, "\n".join(L)


def vendor_review(state: dict) -> tuple[str, str]:
    v = state.get("vendor") or {}; dec = state.get("decision") or {}; ap = state.get("approval") or {}
    title = "Vendor expenditure review"; L = [f"# {title}", "", f"*Workflow `{state['workflow_id']}`*", ""]
    if state.get("failed"): return title, "\n".join(L + ["## Failure", *[f"- {e}" for e in state.get("errors", [])]])
    s = v["summary"]["summary"]; c = v["concentration"]
    L += ["## Spend", f"- Total **{_usd(s['total'])}** across {s['vendors']} vendors, {s['invoices']} invoices (as of {s['as_of_month']})",
          "", "| # | Vendor | Category | Spend | Share |", "|---|---|---|---|---|", *[f"| {i+1} | {r['name']} | {r['category']} | {_usd(r['spend'])} | {_pct(r['share'])} |" for i, r in enumerate(v["summary"]["top"])], "",
          "## Concentration", f"- HHI {c['hhi']:.3f} ({c['risk']}); top-10 vendors = {_pct(c['top10_share'])}; {c['vendors_for_80pct']} vendors make up 80% of spend",
          *[f"- {x['category']}: HHI {x['hhi']:.2f} ({x['risk']}), top vendor {x['top_vendor']} at {_pct(x['top_vendor_share'])}" for x in c["by_category"][:3]], "",
          "## Duplicate invoices", f"- Exact: {len(v['duplicates']['exact'])} · probable: {len(v['duplicates']['probable'])} · potential exposure **{_usd(v['duplicates']['total_exposure'])}**",
          "", "## Anomalies", *[f"- {a['vendor']} invoice {a['invoice_number']}: {_usd(a['amount'])} = {a['multiple_of_baseline']}× vendor median (robust z {a['robust_z']})" for a in v["anomalies"]["invoice_outliers"][:8]], "",
          "## Procurement inefficiencies", f"- Maverick (no-PO) spend {_usd(v['inefficiencies']['maverick_spend']['amount'])} ({_pct(v['inefficiencies']['maverick_spend']['share_of_spend'])} of total)",
          f"- Late payment rate {_pct(v['inefficiencies']['late_payment_rate'])}", "", "## Decisions"]
    for a in dec.get("proposed_actions", []): L.append(f"- `{a['action']}` ({'requires ' + a['requires'] + ' approval' if a['sensitive'] else 'auto'}) — {a['detail']}")
    for aid, r in (ap.get("resolutions") or {}).items(): L.append(f"- Approval #{aid}: **{r['status']}** by `{r.get('by')}` — {r.get('comment') or ''}")
    return title, "\n".join(L)


def executive_summary() -> tuple[str, str]:
    o = M.overview(); m = M.model_detail(); cc = M.class_counts(); conc = V.concentration(); dup = V.duplicates(); h = o["pipeline"]
    title = "Executive summary"
    L = [f"# {title}", "", f"Data window: {o['data_from']} → {o['data_to']}", "", "## Headline metrics",
         f"- Transactions processed: **{o['transactions']:,}** worth **{_usd(o['transaction_value'])}**",
         f"- Fraud alerts (HIGH+CRITICAL): **{o['fraud_alerts']:,}** ({_pct(o['alert_rate'])} of transactions) · CRITICAL: {o['high_risk_transactions']:,} ({_usd(o['high_risk_value'])} at risk)",
         f"- Vendor expenditure: **{_usd(o['vendor_spend'])}** across {o['vendors']} vendors · duplicate-invoice exposure {_usd(dup['total_exposure'])}",
         f"- Pipeline health: **{h.get('status')}** (success rate {_pct(h.get('success_rate'))}, reject rate {_pct(h.get('reject_rate'))})", f"- Pending approvals: {o['open_approvals']}", "",
         "## Risk classes", "| class | transactions | value |", "|---|---|---|", *[f"| {r['risk_class']} | {r['n']:,} | {_usd(r['value'])} |" for r in cc], ""]
    if m:
        t = m["metrics"]["test"]; L += ["## Fraud model (held-out chronological test window)", f"- `{m['version']}` · ROC-AUC {t['roc_auc']:.3f} · precision {t['precision']:.3f} · recall {t['recall']:.3f} · F1 {t['f1']:.3f} · PR-AUC {t['pr_auc']:.3f}",
                                       f"- Confusion matrix: TP {t['confusion_matrix']['tp']}, FP {t['confusion_matrix']['fp']}, FN {t['confusion_matrix']['fn']}, TN {t['confusion_matrix']['tn']}",
                                       "- Metrics are on synthetic data and say nothing about real-world performance.", ""]
    L += ["## Vendor concentration", f"- HHI {conc['hhi']:.3f} ({conc['risk']}); top-10 share {_pct(conc['top10_share'])}", ""]
    return title, "\n".join(L)
