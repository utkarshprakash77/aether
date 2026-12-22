"""Agent 5 – LLM Analytics. question -> validated plan (rules, or LLM JSON re-validated) -> approved tool -> evidence-backed narrative.
Planner never produces SQL; narrative numbers are checked against tool output before display."""
from __future__ import annotations
import re, time, uuid, json
from pydantic import BaseModel, ValidationError
from . import tools as AT
from ..agents import llm
from ..agents.tools import Ctx, REGISTRY, call_tool, log_event
from ..db import agent_runs, analytics_queries, get_engine, jdump, utcnow
from .tools import Period

WORDS = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10, "fifteen": 15, "twenty": 20}
EXAMPLES = ["Which vendors have the highest expenditure?", "What percentage of transactions are flagged as suspicious?", "Which transaction categories show unusual growth?",
            "Identify vendors with abnormal spending patterns", "Summarize fraud trends over the last quarter", "Compare monthly spending across departments",
            "How concentrated is our vendor base?", "Are there duplicate invoices?", "How well does the fraud model perform?"]


class Plan(BaseModel):
    tool: str; args: dict = {}; planner: str = "rules"; rationale: str = ""


def _period(q: str) -> dict:
    if re.search(r"last (full )?quarter|past quarter|previous quarter", q): return {"kind": "last_quarter"}
    m = re.search(r"(?:last|past) (\d+|one|two|three|four|five|six|twelve) months?", q)
    if m: n = WORDS.get(m.group(1)) or (12 if m.group(1) == "twelve" else int(m.group(1))); return {"kind": "last_n_months", "n": n}
    if re.search(r"last month|previous month|latest month", q): return {"kind": "last_month"}
    if re.search(r"year to date|ytd|this year", q): return {"kind": "ytd"}
    return {"kind": "all"}


def rule_plan(q: str) -> Plan | None:
    s = q.lower(); per = _period(s); m = re.search(r"top (\d+|" + "|".join(WORDS) + ")", s); n = None
    if m: n = WORDS.get(m.group(1)) or int(m.group(1))
    vend = "vendor" in s or "supplier" in s
    if re.search(r"duplicate", s) and re.search(r"invoice|vendor|payment", s): return Plan(tool="duplicate_invoices", rationale="duplicate + invoice keywords")
    if vend and re.search(r"concentrat|dependen|hhi|diversif", s): return Plan(tool="analyze_vendor_concentration", args={"period": per}, rationale="vendor concentration keywords")
    if vend and re.search(r"abnormal|anomal|unusual|outlier|spike|irregular", s): return Plan(tool="analyze_vendor_anomalies", args={"period": per}, rationale="vendor + anomaly keywords")
    if re.search(r"department", s) and re.search(r"compar|month|spend", s): return Plan(tool="department_monthly", args={"months": per.get("n", 6) if per["kind"] == "last_n_months" else 6}, rationale="department comparison")
    if re.search(r"percent|rate|share|proportion|how many|%", s) and re.search(r"flag|suspicious|alert|fraud", s): return Plan(tool="flagged_rate", args={"period": per}, rationale="rate of flagged transactions")
    if re.search(r"fraud", s) and re.search(r"trend|summar|over time|pattern|last|recent", s): return Plan(tool="fraud_trend", args={"period": per if per["kind"] != "all" else {"kind": "last_quarter"}, "grain": "month" if "month" in s and "week" not in s else "week"}, rationale="fraud trend")
    if re.search(r"categor", s) and re.search(r"growth|growing|unusual|increase|surge|spike", s) and not vend: return Plan(tool="category_growth", args={"period": per}, rationale="transaction category growth")
    if re.search(r"categor", s) and re.search(r"spend|expenditure|cost", s): return Plan(tool="spend_by_category", args={"period": per}, rationale="spend by category")
    if re.search(r"precision|recall|roc|auc|f1|model perform|how (well|good|accurate)", s): return Plan(tool="model_performance", rationale="model metrics")
    if vend and re.search(r"highest|top|largest|biggest|most|expenditure|spend|rank", s): return Plan(tool="top_vendors", args={"n": n or 10, "period": per}, rationale="vendor ranking")
    return None


PLAN_SYS = ("You route analytics questions to ONE approved tool. Reply JSON only: {\"tool\": <name>, \"args\": {...}}. Tools: " + ", ".join(AT.TOOL_NAMES) +
            ". Args: period={kind: all|last_month|last_quarter|last_n_months|ytd, n}, n (top_vendors), months (department_monthly), grain (fraud_trend). Never output SQL.")


def make_plan(q: str) -> tuple[Plan | None, str]:
    if llm.enabled():
        j = llm.complete_json(PLAN_SYS, q)
        if j and j.get("tool") in AT.TOOL_NAMES:
            try: REGISTRY[j["tool"]].args(**(j.get("args") or {})); return Plan(tool=j["tool"], args=j.get("args") or {}, planner="llm", rationale="llm plan validated against tool schema"), "llm"
            except ValidationError: pass
    return rule_plan(q), "rules"


def _f(x): return f"{x:,.0f}" if abs(x) >= 1000 else f"{x:,.2f}"


def narrate(r: AT.ToolResult) -> str:
    m, rows = r.metrics, r.rows; t = r.tool
    if not rows and t != "model_performance": return f"No data was returned for {r.period or 'this request'}."
    if t == "top_vendors": top = rows[0]; return f"The top {len(rows)} vendors account for ${_f(m['top_n_spend'])} ({m['top_n_share']*100:.1f}%) of ${_f(m['total_spend'])} total spend ({r.period}). {top['name']} leads with ${_f(top['spend'])} ({top['share']*100:.1f}%)."
    if t == "flagged_rate": return f"{m['flagged']:,} of {m['transactions']:,} transactions ({m['flagged_pct']:.2f}%) were flagged HIGH/CRITICAL, and {m['suspicious']:,} ({m['suspicious_pct']:.2f}%) were MEDIUM or above ({r.period})."
    if t == "category_growth":
        u = [x for x in rows if x["unusual"]]; lead = rows[0]
        return (f"{len(u)} categor{'y shows' if len(u)==1 else 'ies show'} unusual growth" + (": " + ", ".join(f"{x['category']} (+{x['growth_pct']:.0f}%)" for x in u[:4]) if u else "") + f". Median category growth is {m['median_growth_pct']:.1f}%; fastest is {lead['category']} at {lead['growth_pct']:+.1f}%.")
    if t == "analyze_vendor_anomalies": x = rows[0]; return f"{len(rows)} invoices ({r.period}) deviate sharply from their vendor's history, totalling ${_f(m['flagged_value'])}. Largest deviation: {x['vendor']} invoice {x['invoice_number']} at ${_f(x['amount'])} = {x['multiple_of_baseline']:.1f}× the vendor median."
    if t == "fraud_trend": return (f"{m['alerts']:,} fraud alerts ({m['critical']:,} critical, ${_f(m['alert_value'])} value) in {r.period}. Alert rate moved from {m['first_half_flagged_pct']:.2f}% (first half) to {m['second_half_flagged_pct']:.2f}% (second half). Top alert categories: {m['top_alert_categories']}.")
    if t == "department_monthly": return f"Total departmental spend over {r.period} is ${_f(m['total'])}; {m['largest_department']} is the largest at ${_f(m['largest_department_spend'])}."
    if t == "spend_by_category": top = rows[0]; return f"Spend totals ${_f(m['total'])} across {m['categories']} categories ({r.period}); {top['category']} is largest at ${_f(top['spend'])} ({top['share']*100:.1f}%)."
    if t == "analyze_vendor_concentration": return f"Overall HHI is {m['hhi']:.3f} ({m['risk']} concentration); top-10 vendors hold {m['top10_share']*100:.1f}% of spend and {m['vendors_for_80pct']} vendors make up 80%. Most concentrated category: {rows[0]['category']} (HHI {rows[0]['hhi']:.2f})."
    if t == "duplicate_invoices": return f"Found {m['exact_sets']} exact duplicate sets and {m['probable_pairs']} probable duplicate pairs with potential exposure ${_f(m['total_exposure'])}."
    if t == "model_performance": return (f"On the held-out chronological test window: precision {m['precision']:.3f}, recall {m['recall']:.3f}, F1 {m['f1']:.3f}, ROC-AUC {m['roc_auc']:.3f} (TP {m['tp']}, FP {m['fp']}, FN {m['fn']}, TN {m['tn']}). Synthetic data: not indicative of production performance.")
    return r.title


def _nums(text: str) -> set[float]:
    return {float(x.replace(",", "")) for x in re.findall(r"\d[\d,]*\.?\d*", text) if x.replace(",", "").replace(".", "", 1).isdigit()}


def grounded(text: str, r: AT.ToolResult) -> bool:
    """Every number the LLM wrote must appear (≈) in the tool evidence (rows, metrics, period labels)."""
    ev = _nums(json.dumps(r.model_dump(), default=str)); ev |= {round(x * 100, 2) for x in ev if 0 < x < 1.0001}
    return all(any(abs(n - e) <= max(.006 * abs(e), .051) for e in ev) for n in _nums(text))


def answer(question: str, user: str = "system") -> dict:
    q = question.strip()[:500]; qid = "q-" + uuid.uuid4().hex[:10]; t0 = time.perf_counter(); ctx = Ctx(qid, user)
    with get_engine().begin() as c: c.execute(agent_runs.insert().values(workflow_id=qid, kind="analytics", status="RUNNING", input=jdump({"question": q}), created_by=user, started_at=utcnow()))
    log_event(qid, "analytics", "agent_start", inp={"question": q})
    plan, src = make_plan(q)
    if plan is None:
        log_event(qid, "analytics", "agent_end", out="refused: no approved tool matches (correct behaviour, not a failure)", status="refused", ms=(time.perf_counter() - t0) * 1000)
        with get_engine().begin() as c: c.execute(agent_runs.update().where(agent_runs.c.workflow_id == qid).values(status="UNSUPPORTED", finished_at=utcnow()))
        return {"query_id": qid, "question": q, "supported": False, "narrative": "I can only answer questions that map to an approved analytical operation — I won't guess or generate ad-hoc queries.", "examples": EXAMPLES}
    log_event(qid, "analytics", "plan", inp=plan.model_dump(), out=plan.rationale)
    res: AT.ToolResult = call_tool(ctx, "analytics", plan.tool, plan.args)
    text, nsrc = narrate(res), "template"
    if llm.enabled() and res.rows:
        out = llm.complete("Rewrite the analytics finding for an executive in <=3 sentences. Use ONLY numbers present in the data. No speculation.", json.dumps({"q": q, "finding": text, "metrics": res.metrics}, default=str))
        if out and grounded(out, res): text, nsrc = out, "llm"
    ms = (time.perf_counter() - t0) * 1000; log_event(qid, "analytics", "agent_end", out=f"{plan.tool}: {len(res.rows)} rows", ms=ms)
    payload = {"query_id": qid, "question": q, "supported": True, "plan": plan.model_dump(), "planner": src, "narrative": text, "narrative_source": nsrc, "result": res.model_dump(), "duration_ms": round(ms, 1)}
    with get_engine().begin() as c:
        c.execute(analytics_queries.insert().values(query_id=qid, username=user, question=q, plan=jdump(plan.model_dump()), result=jdump(payload), planner=src, duration_ms=ms, created_at=utcnow()))
        c.execute(agent_runs.update().where(agent_runs.c.workflow_id == qid).values(status="COMPLETED", finished_at=utcnow()))
    return payload
