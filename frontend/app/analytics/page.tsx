"use client";
import { useState } from "react";
import { Bar, BarChart, CartesianGrid, Cell, Legend, Line, LineChart, Pie, PieChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { Badge, Card, ErrorBox, PageHeader, PALETTE, Table, tooltipStyle } from "@/components/ui";
import { api, download } from "@/lib/api";
import { useApi } from "@/lib/hooks";

function Spec({ r }: { r: any }) {
  const c = r.chart; if (!c || !r.rows.length) return null; const data = r.rows.slice(0, 40);
  const ax = { tick: { fontSize: 10, fill: "#94a3b8" } };
  if (c.type === "pie") return <ResponsiveContainer width="100%" height={300}><PieChart><Pie data={data} dataKey={c.series[0]} nameKey={c.x} outerRadius={110}>{data.map((_: any, i: number) => <Cell key={i} fill={PALETTE[i % PALETTE.length]} />)}</Pie><Tooltip {...tooltipStyle} /><Legend wrapperStyle={{ fontSize: 10 }} /></PieChart></ResponsiveContainer>;
  if (c.type === "line") return <ResponsiveContainer width="100%" height={300}><LineChart data={data}><CartesianGrid stroke="rgba(255,255,255,.06)" /><XAxis dataKey={c.x} {...ax} minTickGap={30} /><YAxis {...ax} /><Tooltip {...tooltipStyle} /><Legend wrapperStyle={{ fontSize: 11 }} />{c.series.map((s: string, i: number) => <Line key={s} dataKey={s} stroke={PALETTE[i % PALETTE.length]} dot={false} />)}</LineChart></ResponsiveContainer>;
  return <ResponsiveContainer width="100%" height={300}><BarChart data={data}><CartesianGrid stroke="rgba(255,255,255,.06)" /><XAxis dataKey={c.x} {...ax} interval={0} angle={-25} textAnchor="end" height={70} /><YAxis {...ax} /><Tooltip {...tooltipStyle} /><Legend wrapperStyle={{ fontSize: 11 }} />{c.series.map((s: string, i: number) => <Bar key={s} dataKey={s} fill={PALETTE[i % PALETTE.length]} />)}</BarChart></ResponsiveContainer>;
}
const fmt = (v: any) => typeof v === "number" ? (Math.abs(v) >= 1000 ? v.toLocaleString("en-US", { maximumFractionDigits: 0 }) : Number(v.toFixed(3)).toString()) : typeof v === "boolean" ? (v ? "yes" : "no") : String(v ?? "–");

export default function Analytics() {
  const ex = useApi<string[]>("/api/analytics/examples"); const hist = useApi("/api/analytics/history"); const [q, setQ] = useState(""); const [ans, setAns] = useState<any>(null); const [err, setErr] = useState(""); const [busy, setBusy] = useState(false);
  async function ask(text: string) { if (text.trim().length < 3) return; setBusy(true); setErr(""); setQ(text); try { setAns(await api("/api/analytics/query", { method: "POST", body: { question: text } })); hist.reload(); } catch (e: any) { setErr(e.message); } finally { setBusy(false); } }
  const r = ans?.result;
  return (<>
    <PageHeader title="LLM Analytics" sub="Questions are mapped to a closed set of validated, parameterised analytical tools — the model never writes or runs SQL" />
    <Card className="mb-4"><form onSubmit={e => { e.preventDefault(); ask(q); }} className="flex gap-2"><input aria-label="question" className="input flex-1" placeholder="Ask about vendors, fraud, spend…" value={q} onChange={e => setQ(e.target.value)} maxLength={500} /><button className="btn btn-primary" disabled={busy}>{busy ? "Analysing…" : "Ask"}</button></form>
      <div className="flex flex-wrap gap-2 mt-3">{ex.data?.map(e => <button key={e} className="btn text-xs" onClick={() => ask(e)}>{e}</button>)}</div></Card>
    {err && <ErrorBox msg={err} />}
    {ans && !ans.supported && <Card title="Not supported"><p className="text-sm" data-testid="unsupported">{ans.narrative}</p></Card>}
    {ans?.supported && <div className="space-y-4" data-testid="answer">
      <Card title={r.title} right={<div className="flex gap-2 items-center"><Badge color="#818cf8">planner: {ans.planner}</Badge><Badge color="#5eead4">narrative: {ans.narrative_source}</Badge><span className="text-xs text-slate-500">{ans.duration_ms} ms</span></div>}>
        <p className="text-[15px] text-slate-100" data-testid="narrative">{ans.narrative}</p><p className="text-xs text-slate-400 mt-2">Period: {r.period} · tool <code>{ans.plan.tool}</code> · args <code>{JSON.stringify(ans.plan.args)}</code></p>
        <div className="flex gap-2 mt-3">{(["csv", "md", "json"] as const).map(f => <button key={f} className="btn text-xs" onClick={() => download(`/api/analytics/export/${ans.query_id}?format=${f}`, `${ans.query_id}.${f}`)}>Export {f.toUpperCase()}</button>)}</div></Card>
      <div className="grid xl:grid-cols-3 gap-4"><Card title="Chart" className="xl:col-span-2"><Spec r={r} /></Card>
        <Card title="Key metrics"><dl className="text-sm space-y-1">{Object.entries(r.metrics).map(([k, v]) => <div key={k} className="flex justify-between gap-3"><dt className="text-slate-400">{k.replace(/_/g, " ")}</dt><dd className="tabular-nums text-right">{fmt(v)}</dd></div>)}</dl>{r.notes.map((n: string) => <p key={n} className="text-[11px] text-slate-500 mt-2">{n}</p>)}</Card></div>
      <Card title="Data"><Table rows={r.rows.slice(0, 50)} cols={r.columns.map((c: string) => ({ key: c, label: c.replace(/_/g, " "), align: typeof r.rows[0]?.[c] === "number" ? "right" as const : undefined, render: (x: any) => fmt(x[c]) }))} /></Card>
      <Card title="Evidence & citations">{r.citations.map((c: any, i: number) => <div key={i} className="text-[13px] mb-2" data-testid="citation"><b>{c.source}</b> — {c.aggregation}<div className="text-xs text-slate-400">filters {JSON.stringify(c.filters)} · {c.rows_aggregated?.toLocaleString()} underlying records{c.sample_record_ids?.length ? ` · sample ids: ${c.sample_record_ids.join(", ")}` : ""}</div></div>)}</Card></div>}
    <Card title="Recent queries" className="mt-4">{hist.data && <Table rows={hist.data.slice(0, 10)} cols={[{ key: "created_at", label: "When", render: r => String(r.created_at).slice(5, 19) }, { key: "username", label: "User" }, { key: "question", label: "Question" }, { key: "planner", label: "Planner" }, { key: "duration_ms", label: "ms", align: "right", render: r => Number(r.duration_ms).toFixed(0) }]} />}</Card></>);
}
