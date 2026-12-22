"use client";
import { useState } from "react";
import { Bar, BarChart, CartesianGrid, Cell, Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { Badge, Card, ErrorBox, Loading, PageHeader, RISK_COLOR, Stat, Table, tooltipStyle } from "@/components/ui";
import { api, num, pct, usd } from "@/lib/api";
import { useApi } from "@/lib/hooks";

function Heatmap({ rows }: { rows: any[] }) {
  const cats = Array.from(new Set(rows.map(r => r.cat))); const key = (c: string, b: number) => rows.find(r => r.cat === c && r.bucket === b);
  const max = Math.max(...rows.map(r => r.avg_prob), 0.0001); const labels = ["00-04", "04-08", "08-12", "12-16", "16-20", "20-24"];
  return (<div className="overflow-auto"><table className="text-[11px]"><thead><tr><th className="th">category</th>{labels.map(l => <th key={l} className="th">{l}h</th>)}</tr></thead><tbody>
    {cats.map(c => <tr key={c}><td className="td text-slate-300">{c}</td>{[0, 1, 2, 3, 4, 5].map(b => { const r = key(c, b); const a = r ? Math.min(r.avg_prob / max, 1) : 0;
      return <td key={b} className="td p-0"><div title={r ? `${num(r.n)} txns · avg p=${(r.avg_prob * 100).toFixed(2)}% · ${r.flagged} flagged` : "none"} className="w-16 h-7 grid place-items-center tabular-nums" style={{ background: `rgba(248,113,113,${0.08 + a * 0.8})` }}>{r ? (r.avg_prob * 100).toFixed(1) : ""}</div></td>; })}</tr>)}</tbody></table>
    <p className="text-[11px] text-slate-500 mt-1">Average model fraud probability (%) by merchant category and 4-hour window</p></div>);
}

function Detail({ id, onClose }: { id: string; onClose: () => void }) {
  const { data, error } = useApi(`/api/fraud/transactions/${id}`); const [msg, setMsg] = useState("");
  async function run() { try { const r = await api("/api/agents/workflows/transaction", { method: "POST", body: { txn_id: id } }); setMsg(`Workflow ${r.workflow_id} → ${r.status}. See Agent Command Center.`); } catch (e: any) { setMsg(e.message); } }
  return (<div className="fixed inset-y-0 right-0 w-[460px] bg-ink-900/95 backdrop-blur border-l border-white/10 p-5 overflow-auto z-50" data-testid="txn-detail">
    <div className="flex justify-between items-center mb-3"><h3 className="font-semibold">{id}</h3><button className="btn" onClick={onClose}>Close</button></div>
    {error && <ErrorBox msg={error} />}{!data ? <Loading /> : <div className="space-y-4 text-sm">
      <div className="flex items-center gap-2"><Badge>{data.score.risk_class}</Badge><span className="text-2xl font-semibold">{pct(data.score.fraud_prob)}</span><span className="text-xs text-slate-400">confidence {data.score.confidence} · uncertainty {(1 - data.score.confidence).toFixed(2)}</span></div>
      <div className="text-slate-300">{usd(data.transaction.amount)} · {data.transaction.merchant_category} · {data.transaction.channel} · {data.transaction.country} · {String(data.transaction.ts).slice(0, 16)}</div>
      <div className="text-xs text-slate-400">account {data.transaction.account_number} · device {data.transaction.device_id}</div>
      <div><div className="text-xs uppercase text-slate-400 mb-1">Triggered indicators</div>{data.score.indicators.length ? data.score.indicators.map((i: any) => <div key={i.rule} className="text-[13px]"><code className="text-accent">{i.rule}</code> — {i.description}</div>) : <span className="text-slate-500">none</span>}</div>
      <div><div className="text-xs uppercase text-slate-400 mb-1">SHAP contributions (log-odds)</div>
        <ResponsiveContainer width="100%" height={data.shap.length * 30 + 20}><BarChart data={data.shap} layout="vertical"><XAxis type="number" tick={{ fontSize: 10, fill: "#94a3b8" }} /><YAxis type="category" dataKey="feature" width={120} tick={{ fontSize: 11, fill: "#cbd5e1" }} />
          <Tooltip {...tooltipStyle} formatter={(x: any) => Number(x).toFixed(3)} /><Bar dataKey="shap">{data.shap.map((s: any) => <Cell key={s.feature} fill={s.shap > 0 ? "#f87171" : "#4ade80"} />)}</Bar></BarChart></ResponsiveContainer></div>
      <div className="text-slate-300"><span className="text-xs uppercase text-slate-400">Recommended</span><br />{data.score.recommended_action}</div>
      <button className="btn btn-primary" onClick={run}>Run agent workflow</button>{msg && <div className="text-xs text-slate-300" role="status">{msg}</div>}</div>}</div>);
}

export default function Fraud() {
  const s = useApi("/api/fraud/summary", 30000); const [cls, setCls] = useState(""); const [minP, setMinP] = useState(0); const [sel, setSel] = useState<string | null>(null); const [queue, setQueue] = useState(true);
  const t = useApi(`/api/fraud/transactions?limit=50&queue_only=${queue}${cls ? `&risk_class=${cls}` : ""}&min_prob=${minP}`, 20000);
  if (s.error) return <ErrorBox msg={s.error} />; if (!s.data) return <Loading />;
  const m = s.data.model?.metrics?.test, cm = m?.confusion_matrix, th = s.data.model?.thresholds;
  const imp = s.data.model ? Object.entries(s.data.model.metrics.feature_importance).slice(0, 8).map(([k, v]) => ({ feature: k, importance: v })) : [];
  return (<>
    <PageHeader title="Fraud Intelligence" sub="Hybrid scoring: calibrated XGBoost + rules + IsolationForest · SHAP explanations · decisions never made by an LLM" />
    {m && <div className="grid grid-cols-2 xl:grid-cols-6 gap-3 mb-4">{[["Precision", m.precision], ["Recall", m.recall], ["F1-score", m.f1], ["ROC-AUC", m.roc_auc], ["PR-AUC", m.pr_auc], ["Brier", m.brier]].map(([k, v]: any) => <Stat key={k} label={k} value={v.toFixed(3)} sub="held-out test window" />)}</div>}
    <div className="grid xl:grid-cols-3 gap-4 mb-4">
      <Card title="Fraud probability distribution (log scale)"><ResponsiveContainer width="100%" height={230}><BarChart data={s.data.distribution}><CartesianGrid stroke="rgba(255,255,255,.06)" /><XAxis dataKey="lo" tick={{ fontSize: 10, fill: "#94a3b8" }} unit="%" /><YAxis scale="log" domain={[1, "auto"]} allowDataOverflow tick={{ fontSize: 10, fill: "#94a3b8" }} />
        <Tooltip {...tooltipStyle} formatter={(x: any) => num(x)} /><Bar dataKey="count" fill="#818cf8" /></BarChart></ResponsiveContainer></Card>
      <Card title="Confusion matrix (test)">{cm && <div className="grid grid-cols-2 gap-2 text-center" data-testid="confusion">{[["TN", cm.tn, "#4ade80"], ["FP", cm.fp, "#fbbf24"], ["FN", cm.fn, "#f87171"], ["TP", cm.tp, "#5eead4"]].map(([k, v, c]: any) =>
        <div key={k} className="rounded-lg p-4" style={{ background: c + "22", border: `1px solid ${c}55` }}><div className="text-xs text-slate-400">{k}</div><div className="text-xl font-semibold tabular-nums">{num(v)}</div></div>)}</div>}
        {th && <p className="text-[11px] text-slate-500 mt-2">thresholds (validation-selected): MEDIUM ≥{th.medium.toFixed(3)} · HIGH ≥{th.high.toFixed(3)} · CRITICAL ≥{th.critical.toFixed(3)}</p>}</Card>
      <Card title="Top feature importances"><ResponsiveContainer width="100%" height={230}><BarChart data={imp} layout="vertical"><XAxis type="number" tick={{ fontSize: 10, fill: "#94a3b8" }} /><YAxis type="category" dataKey="feature" width={110} tick={{ fontSize: 10, fill: "#cbd5e1" }} /><Tooltip {...tooltipStyle} /><Bar dataKey="importance" fill="#5eead4" /></BarChart></ResponsiveContainer></Card>
      <Card title="Fraud detection trend" className="xl:col-span-2"><ResponsiveContainer width="100%" height={240}><LineChart data={s.data.trend}><CartesianGrid stroke="rgba(255,255,255,.06)" /><XAxis dataKey="date" tick={{ fontSize: 10, fill: "#94a3b8" }} minTickGap={40} /><YAxis tick={{ fontSize: 10, fill: "#94a3b8" }} /><Tooltip {...tooltipStyle} />
        <Line dataKey="flagged" name="flagged (HIGH+CRITICAL)" stroke="#fbbf24" dot={false} /><Line dataKey="labelled_fraud" name="synthetic ground-truth fraud" stroke="#818cf8" dot={false} strokeDasharray="4 3" /></LineChart></ResponsiveContainer></Card>
      <Card title="Transaction risk heatmap"><Heatmap rows={s.data.heatmap} /></Card>
    </div>
    <Card title={queue ? "Investigation queue" : "Scored transactions"} right={<div className="flex gap-2 items-center text-xs">
      <label className="flex gap-1 items-center"><input type="checkbox" checked={queue} onChange={e => setQueue(e.target.checked)} />queue only</label>
      <select aria-label="risk class" className="input py-1" value={cls} onChange={e => setCls(e.target.value)}><option value="">all classes</option>{["CRITICAL", "HIGH", "MEDIUM", "LOW"].map(c => <option key={c}>{c}</option>)}</select>
      <select aria-label="min probability" className="input py-1" value={minP} onChange={e => setMinP(Number(e.target.value))}>{[0, .25, .5, .75, .9].map(x => <option key={x} value={x}>p ≥ {x}</option>)}</select></div>}>
      {t.error ? <ErrorBox msg={t.error} /> : <><div className="text-xs text-slate-400 mb-2">{t.data ? `${num(t.data.total)} matching · showing top ${t.data.rows.length} by probability` : ""}</div>
        <Table onRow={r => setSel(r.txn_id)} rows={t.data?.rows ?? []} cols={[{ key: "txn_id", label: "Txn" }, { key: "ts", label: "Time", render: r => String(r.ts).slice(0, 16) }, { key: "amount", label: "Amount", align: "right", render: r => usd(r.amount) },
          { key: "merchant_category", label: "Category" }, { key: "country", label: "Ctry" }, { key: "account_number", label: "Account" }, { key: "fraud_prob", label: "P(fraud)", align: "right", render: r => pct(r.fraud_prob, 1) },
          { key: "risk_class", label: "Class", render: r => <Badge>{r.risk_class}</Badge> }, { key: "indicators", label: "Indicators", render: r => <span className="text-slate-400">{r.indicators.map((i: any) => i.rule).slice(0, 2).join(", ")}</span> }, { key: "case_status", label: "Case" }]} /></>}
    </Card>
    {sel && <Detail id={sel} onClose={() => setSel(null)} />}</>);
}
