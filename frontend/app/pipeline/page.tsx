"use client";
import { useState } from "react";
import { Bar, BarChart, CartesianGrid, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { Badge, Card, ErrorBox, Loading, PageHeader, Stat, Table, tooltipStyle } from "@/components/ui";
import { api, num, pct } from "@/lib/api";
import { useApi } from "@/lib/hooks";

export default function Pipeline() {
  const m = useApi("/api/pipeline/metrics", 5000); const r = useApi("/api/pipeline/runs", 5000); const [msg, setMsg] = useState("");
  async function start(mode: string) { try { await api("/api/pipeline/runs", { method: "POST", body: { mode, events: 5000 } }); setMsg(`${mode} run started`); setTimeout(() => { m.reload(); r.reload(); }, 1500); } catch (e: any) { setMsg(e.message); } }
  if (m.error) return <ErrorBox msg={m.error} />; if (!m.data) return <Loading />;
  const t = m.data.totals, h = m.data.health; const stages = Object.entries(m.data.last_batch_stage_seconds).map(([stage, s]) => ({ stage, seconds: s }));
  const hist = m.data.history.filter((x: any) => x.throughput_rps).map((x: any) => ({ ...x, label: `${x.kind}:${String(x.started_at).slice(11, 19)}` }));
  const col = (s: string) => s === "SUCCEEDED" ? "#4ade80" : s === "RUNNING" ? "#38bdf8" : "#f87171";
  return (<>
    <PageHeader title="Data Pipeline Monitor" sub="Ingest → Validate → Clean → Transform → Features → Score → Store" right={<div className="flex gap-2 items-center">{msg && <span className="text-xs text-slate-300" role="status">{msg}</span>}<button className="btn" onClick={() => start("stream")}>Simulate stream (5k events)</button><button className="btn" onClick={() => start("batch")}>Re-run batch (idempotent)</button></div>} />
    <div className="grid grid-cols-2 xl:grid-cols-6 gap-3 mb-4">
      <Stat label="Records processed" value={num(t.rows_in)} sub={`${t.runs} runs`} /><Stat label="Valid" value={num(t.valid)} tone="ok" /><Stat label="Failed records" value={num(t.rejected)} sub={`${pct(t.rows_in ? t.rejected / t.rows_in : 0)} of input`} tone={t.rejected ? "warn" : undefined} />
      <Stat label="Duplicates removed" value={num(t.dups)} /><Stat label="Retries" value={num(t.retries)} /><Stat label="Health" value={h.status} tone={h.status === "HEALTHY" ? "ok" : h.status === "DEGRADED" ? "warn" : "danger"} sub={h.runs ? `${pct(h.success_rate, 0)} success` : ""} /></div>
    <div className="grid xl:grid-cols-3 gap-4 mb-4">
      <Card title="Ingestion throughput (rows/s per run)" className="xl:col-span-2"><ResponsiveContainer width="100%" height={250}><BarChart data={hist}><CartesianGrid stroke="rgba(255,255,255,.06)" /><XAxis dataKey="label" tick={{ fontSize: 9, fill: "#94a3b8" }} /><YAxis tick={{ fontSize: 10, fill: "#94a3b8" }} /><Tooltip {...tooltipStyle} formatter={(x: any) => num(x)} /><Bar dataKey="throughput_rps" name="rows/s" fill="#5eead4" maxBarSize={72} radius={[4, 4, 0, 0]} /></BarChart></ResponsiveContainer></Card>
      <Card title="Last batch: seconds per stage"><ResponsiveContainer width="100%" height={250}><BarChart data={stages} layout="vertical"><XAxis type="number" tick={{ fontSize: 10, fill: "#94a3b8" }} /><YAxis type="category" dataKey="stage" width={95} tick={{ fontSize: 11, fill: "#cbd5e1" }} /><Tooltip {...tooltipStyle} /><Bar dataKey="seconds" fill="#818cf8" /></BarChart></ResponsiveContainer></Card>
    </div>
    <div className="grid xl:grid-cols-3 gap-4"><Card title="Execution history" className="xl:col-span-2">{r.data && <Table rows={r.data.slice(0, 15)} cols={[{ key: "run_id", label: "Run" }, { key: "kind", label: "Kind" }, { key: "status", label: "Status", render: x => <Badge color={col(x.status)}>{x.status}</Badge> }, { key: "rows_in", label: "In", align: "right", render: x => num(x.rows_in) }, { key: "rows_rejected", label: "Rejected", align: "right", render: x => num(x.rows_rejected) },
      { key: "chunks", label: "Chunks", render: x => `${x.chunks_done}/${x.chunks_total}` }, { key: "throughput_rps", label: "rows/s", align: "right", render: x => num(x.throughput_rps == null ? null : Math.round(x.throughput_rps)) }, { key: "latency_ms_p95", label: "p95 latency", align: "right", render: x => x.latency_ms_p95 ? `${x.latency_ms_p95.toFixed(0)} ms` : "–" }]} />}{r.data?.some((x: any) => x.error) && <div className="mt-2 text-xs text-danger">{r.data.filter((x: any) => x.error).slice(0, 3).map((x: any) => <div key={x.run_id}>{x.run_id}: {x.error}</div>)}</div>}</Card>
      <Card title="Rejected records by reason"><Table rows={m.data.rejects_by_reason} cols={[{ key: "reason", label: "Reason" }, { key: "n", label: "Sampled", align: "right" }]} /><p className="text-[11px] text-slate-500 mt-2">Samples retained for triage (≤20 per chunk); counts above are totals.</p></Card></div></>);
}
