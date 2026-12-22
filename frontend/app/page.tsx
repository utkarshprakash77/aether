"use client";
import { Area, AreaChart, Bar, BarChart, CartesianGrid, Cell, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { Badge, Card, ErrorBox, Loading, PageHeader, RISK_COLOR, Stat, tooltipStyle } from "@/components/ui";
import { num, pct, usd } from "@/lib/api";
import { useApi } from "@/lib/hooks";

export default function Overview() {
  const o = useApi("/api/overview", 15000); const f = useApi("/api/fraud/summary", 30000); const v = useApi("/api/vendors/summary", 60000);
  if (o.error) return <ErrorBox msg={o.error} />; if (!o.data) return <Loading />;
  const d = o.data, h = d.pipeline, m = d.model;
  const tone = h.status === "HEALTHY" ? "ok" : h.status === "DEGRADED" ? "warn" : "danger";
  return (<>
    <PageHeader title="Executive Overview" sub={`Data window ${d.data_from} → ${d.data_to} · all figures computed live from the database`} />
    <div className="grid grid-cols-2 xl:grid-cols-6 gap-3 mb-4">
      <Stat label="Transactions processed" value={num(d.transactions)} sub={`${usd(d.transaction_value, true)} total value`} />
      <Stat label="Fraud alerts" value={num(d.fraud_alerts)} sub={`${pct(d.alert_rate)} of transactions (HIGH+CRITICAL)`} tone="warn" />
      <Stat label="High-risk transactions" value={num(d.high_risk_transactions)} sub={`${usd(d.high_risk_value, true)} at risk (CRITICAL)`} tone="danger" />
      <Stat label="Vendor expenditure" value={usd(d.vendor_spend, true)} sub={`${d.vendors} vendors · ${num(d.invoices)} invoices`} />
      <Stat label="Pipeline health" value={h.status} tone={tone as any} sub={h.runs ? `${pct(h.success_rate, 0)} success · ${pct(h.reject_rate)} rejected` : "no runs yet"} />
      <Stat label="Pending approvals" value={d.open_approvals} sub={m ? `model AUC ${m.roc_auc?.toFixed(3)}` : "no model"} tone={d.open_approvals ? "warn" : undefined} />
    </div>
    <div className="grid xl:grid-cols-3 gap-4">
      <Card title="Daily alert volume" className="xl:col-span-2">
        {f.data ? <ResponsiveContainer width="100%" height={260}><AreaChart data={f.data.trend}><CartesianGrid stroke="rgba(255,255,255,.06)" /><XAxis dataKey="date" tick={{ fontSize: 10, fill: "#94a3b8" }} minTickGap={40} /><YAxis tick={{ fontSize: 10, fill: "#94a3b8" }} />
          <Tooltip {...tooltipStyle} /><Area dataKey="flagged" name="HIGH+CRITICAL" stroke="#fbbf24" fill="#fbbf2433" /><Area dataKey="critical" name="CRITICAL" stroke="#f87171" fill="#f8717133" /></AreaChart></ResponsiveContainer> : <Loading />}
      </Card>
      <Card title="Transactions by risk class">
        {f.data ? <ResponsiveContainer width="100%" height={260}><BarChart data={f.data.classes} layout="vertical"><XAxis type="number" scale="sqrt" tick={{ fontSize: 10, fill: "#94a3b8" }} /><YAxis type="category" dataKey="risk_class" tick={{ fontSize: 11, fill: "#cbd5e1" }} width={70} />
          <Tooltip {...tooltipStyle} formatter={(x: any) => num(x)} /><Bar dataKey="n" name="transactions">{f.data.classes.map((c: any) => <Cell key={c.risk_class} fill={RISK_COLOR[c.risk_class]} />)}</Bar></BarChart></ResponsiveContainer> : <Loading />}
        <p className="text-[11px] text-slate-500 mt-1">sqrt scale so rare classes remain visible</p>
      </Card>
      <Card title="Top 10 vendors by spend" className="xl:col-span-2">
        {v.data ? <ResponsiveContainer width="100%" height={260}><BarChart data={v.data.top}><XAxis dataKey="name" tick={{ fontSize: 9, fill: "#94a3b8" }} interval={0} angle={-25} textAnchor="end" height={70} /><YAxis tickFormatter={(x) => usd(x, true)} tick={{ fontSize: 10, fill: "#94a3b8" }} />
          <Tooltip {...tooltipStyle} formatter={(x: any) => usd(x)} /><Bar dataKey="spend" fill="#5eead4" radius={[4, 4, 0, 0]} /></BarChart></ResponsiveContainer> : <Loading />}
      </Card>
      <Card title="Fraud model (held-out test window)">
        {m ? <div className="space-y-2 text-sm"><div className="text-xs text-slate-400">{m.version}</div>
          {[["ROC-AUC", m.roc_auc], ["Precision", m.precision], ["Recall", m.recall], ["F1", m.f1]].map(([k, x]: any) => <div key={k} className="flex justify-between"><span className="text-slate-400">{k}</span><span className="tabular-nums">{x?.toFixed(3)}</span></div>)}
          <p className="text-[11px] text-slate-500 pt-2">Synthetic data — not indicative of real-world performance.</p></div> : <span className="text-slate-400 text-sm">No trained model.</span>}
        <div className="mt-3"><Badge color={tone === "ok" ? "#4ade80" : tone === "warn" ? "#fbbf24" : "#f87171"}>pipeline {h.status}</Badge></div>
      </Card>
    </div></>);
}
