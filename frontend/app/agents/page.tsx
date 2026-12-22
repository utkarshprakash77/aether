"use client";
import { useState } from "react";
import { Badge, Card, ErrorBox, Loading, PageHeader, Table } from "@/components/ui";
import { api, getUser } from "@/lib/api";
import { useApi } from "@/lib/hooks";

const STATE_COLOR: Record<string, string> = { HEALTHY: "#4ade80", IDLE: "#94a3b8", DEGRADED: "#fbbf24" };
const WF_COLOR: Record<string, string> = { COMPLETED: "#4ade80", AWAITING_APPROVAL: "#fbbf24", FAILED: "#f87171", RUNNING: "#38bdf8" };

function Trace({ id }: { id: string }) {
  const { data, error } = useApi(`/api/agents/workflows/${id}`);
  if (error) return <ErrorBox msg={error} />; if (!data) return <Loading />;
  const ev = data.events.filter((e: any) => e.event_type !== "tool_call" || true);
  return (<div className="space-y-3 text-sm" data-testid="trace">
    <div className="flex gap-2 items-center"><b>{data.workflow_id}</b><Badge color={WF_COLOR[data.status]}>{data.status}</Badge>{data.pending_node?.length > 0 && <span className="text-xs text-warn">waiting at: {data.pending_node.join(", ")}</span>}</div>
    <div className="text-xs uppercase text-slate-400">Execution trace</div>
    <ol className="border-l border-white/15 ml-1 pl-4 space-y-1 max-h-72 overflow-auto">{ev.map((e: any) => <li key={e.event_id} className="relative text-[12px]"><span className="absolute -left-[21px] top-1.5 w-2 h-2 rounded-full" style={{ background: e.status === "error" || e.status === "denied" ? "#f87171" : e.event_type === "tool_call" ? "#818cf8" : "#5eead4" }} />
      <span className="text-slate-400">{String(e.ts).slice(11, 23)}</span> <b>{e.agent}</b> · {e.event_type}{e.tool ? ` · ${e.tool}` : ""} {e.duration_ms != null && <span className="text-slate-500">{Number(e.duration_ms).toFixed(0)}ms</span>} <span className="text-slate-500">{e.output_summary?.slice(0, 90)}</span></li>)}</ol>
    <div className="text-xs uppercase text-slate-400">Agent messages (structured)</div>
    <div className="space-y-1 max-h-40 overflow-auto">{data.messages.map((m: any, i: number) => <div key={i} className="text-[12px] text-slate-300"><code className="text-accent">{m.sender}→{m.recipient}</code> {m.kind} <span className="text-slate-500">{JSON.stringify(m.payload).slice(0, 100)}</span></div>)}</div>
    <div className="text-xs uppercase text-slate-400">Checkpoints</div><div className="text-[12px] text-slate-400">{data.checkpoints.map((c: any) => `#${c.seq} ${c.node}`).join("  →  ")}</div>
    {data.state?.fraud && <div className="glass p-3"><div className="text-xs text-slate-400">Fraud agent output</div><div>p={data.state.fraud.fraud_probability} · {data.state.fraud.risk_class} · confidence {data.state.fraud.confidence}</div><div className="text-[12px] text-slate-300 mt-1">{data.state.fraud.narrative}</div></div>}
    {data.state?.report_id && <div className="text-xs text-slate-400">Report #{data.state.report_id} saved (see report below)</div>}</div>);
}

export default function Agents() {
  const ag = useApi("/api/agents", 8000); const wf = useApi("/api/agents/workflows", 6000); const ap = useApi("/api/approvals", 6000); const ev = useApi("/api/agents/events?event_type=tool_call&limit=40", 8000);
  const q = useApi("/api/fraud/transactions?queue_only=true&limit=5&risk_class=CRITICAL");
  const [sel, setSel] = useState<string | null>(null); const [msg, setMsg] = useState(""); const [busy, setBusy] = useState(false); const user = getUser();
  async function start(kind: "vendor" | "transaction", txn?: string) { setBusy(true); setMsg(""); try { const r = await api(`/api/agents/workflows/${kind}`, { method: "POST", body: kind === "vendor" ? undefined : { txn_id: txn } }); setSel(r.workflow_id); setMsg(`${r.workflow_id}: ${r.status}`); wf.reload(); ap.reload(); ag.reload(); } catch (e: any) { setMsg(e.message); } finally { setBusy(false); } }
  async function decide(id: number, status: string) { try { const r = await api(`/api/approvals/${id}/decision`, { method: "POST", body: { status, comment: `${status.toLowerCase()} via dashboard` } }); setMsg(`approval ${id} ${status}: workflow ${r.status}`); wf.reload(); ap.reload(); ag.reload(); } catch (e: any) { setMsg(e.message); } }
  if (ag.error) return <ErrorBox msg={ag.error} />; if (!ag.data) return <Loading />;
  const can = (p: string) => ["admin", "risk_analyst", "compliance_officer"].includes(user?.role) || p === "";
  return (<>
    <PageHeader title="AI Agent Command Center" sub="LangGraph workflow · typed agent messages · durable checkpoints · human-in-the-loop approvals" right={<div className="flex gap-2 items-center">{msg && <span className="text-xs text-slate-300" role="status">{msg}</span>}<button className="btn btn-primary" disabled={busy || !can("x")} onClick={() => start("vendor")}>Run vendor review</button></div>} />
    <div className="grid md:grid-cols-2 xl:grid-cols-4 gap-3 mb-4">{ag.data.map((a: any) => <div key={a.id} className="glass p-3" data-testid={`agent-${a.id}`}><div className="flex justify-between items-start gap-2"><b className="text-sm">{a.name}</b><Badge color={STATE_COLOR[a.state]}>{a.state}</Badge></div>
      <p className="text-[11px] text-slate-400 mt-1 h-12 overflow-hidden">{a.description}</p><div className="text-[11px] text-slate-300 mt-1 grid grid-cols-2 gap-x-2"><span>runs {a.runs}</span><span>failures {a.failures}</span><span>retries {a.retries}</span><span>tool calls {a.tool_calls}</span><span>denied {a.permission_denials}</span><span>avg {a.avg_ms ? a.avg_ms.toFixed(0) + "ms" : "–"}</span></div>
      <div className="text-[10px] text-slate-500 mt-1 truncate" title={a.tools.join(", ")}>tools: {a.tools.join(", ") || "–"}</div></div>)}</div>
    <div className="grid xl:grid-cols-3 gap-4 mb-4">
      <Card title="Human approval requests" className="xl:col-span-3">{ap.data && <Table rows={ap.data} empty="No approval requests yet — run a workflow on a CRITICAL transaction" cols={[{ key: "approval_id", label: "#" }, { key: "workflow_id", label: "Workflow", render: r => <button className="text-accent underline" onClick={() => setSel(r.workflow_id)}>{r.workflow_id}</button> }, { key: "action", label: "Action" }, { key: "requires_role", label: "Level" },
        { key: "status", label: "Status", render: r => <Badge color={r.status === "PENDING" ? "#fbbf24" : r.status === "APPROVED" ? "#4ade80" : "#f87171"}>{r.status}</Badge> }, { key: "decided_by", label: "By" },
        { key: "act", label: "", render: r => r.can_decide ? <span className="flex gap-1"><button className="btn py-0.5" onClick={() => decide(r.approval_id, "APPROVED")}>Approve</button><button className="btn py-0.5" onClick={() => decide(r.approval_id, "REJECTED")}>Reject</button></span> : r.status === "PENDING" ? <span className="text-[11px] text-slate-500">needs {r.requires_role === "sensitive" ? "compliance or admin" : "analyst or above"}</span> : "" }]} />}</Card>
      <Card title="Start transaction workflow (top CRITICAL items in the investigation queue)" className="xl:col-span-3">{q.error ? <ErrorBox msg={q.error} /> : q.data ? <div className="flex flex-wrap gap-3">{q.data.rows.map((r: any) => <div key={r.txn_id} className="flex items-center gap-2 text-xs glass px-3 py-2"><span>{r.txn_id}</span><Badge>{r.risk_class}</Badge><button className="btn py-0.5" disabled={busy} onClick={() => start("transaction", r.txn_id)}>Run</button></div>)}</div> : <Loading />}</Card>
    </div>
    <div className="grid xl:grid-cols-2 gap-4">
      <Card title="Active & recent workflows">{wf.data && <Table onRow={r => setSel(r.workflow_id)} rows={wf.data} cols={[{ key: "workflow_id", label: "Workflow" }, { key: "kind", label: "Kind" }, { key: "status", label: "Status", render: r => <Badge color={WF_COLOR[r.status] || "#94a3b8"}>{r.status}</Badge> }, { key: "created_by", label: "By" }, { key: "started_at", label: "Started", render: r => String(r.started_at).slice(5, 19) }]} />}</Card>
      <Card title={sel ? "Workflow detail" : "Tool invocation log"}>{sel ? <Trace id={sel} /> : ev.data && <Table rows={ev.data} cols={[{ key: "ts", label: "Time", render: r => String(r.ts).slice(11, 19) }, { key: "agent", label: "Agent" }, { key: "tool", label: "Tool" }, { key: "status", label: "Status", render: r => <Badge color={r.status === "ok" ? "#4ade80" : "#f87171"}>{r.status}</Badge> }, { key: "duration_ms", label: "ms", align: "right", render: r => Number(r.duration_ms).toFixed(1) }]} />}
        {sel && <button className="btn mt-3" onClick={() => setSel(null)}>Back to tool log</button>}</Card>
    </div></>);
}
