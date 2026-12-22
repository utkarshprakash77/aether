"use client";
import { Area, AreaChart, Bar, BarChart, CartesianGrid, Cell, Legend, Line, LineChart, Pie, PieChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { Badge, Card, ErrorBox, Loading, PageHeader, PALETTE, Stat, Table, tooltipStyle } from "@/components/ui";
import { num, pct, usd } from "@/lib/api";
import { useApi } from "@/lib/hooks";

export default function Vendors() {
  const s = useApi("/api/vendors/summary"); const c = useApi("/api/vendors/concentration"); const a = useApi("/api/vendors/anomalies"); const d = useApi("/api/vendors/duplicates");
  const i = useApi("/api/vendors/inefficiencies"); const q = useApi("/api/vendors/comparison?grain=quarter"); const p = useApi("/api/vendors/performance?limit=8");
  if (s.error) return <ErrorBox msg={s.error} />; if (!s.data) return <Loading />;
  const S = s.data.summary;
  return (<>
    <PageHeader title="Vendor Intelligence" sub={`Spend through ${S.as_of_month} · ${S.vendors} vendors · ${S.categories} categories`} />
    <div className="grid grid-cols-2 xl:grid-cols-5 gap-3 mb-4">
      <Stat label="Total vendor spend" value={usd(S.total, true)} sub={`${num(S.invoices)} invoices`} />
      <Stat label="Concentration (HHI)" value={c.data ? c.data.hhi.toFixed(3) : "…"} sub={c.data ? `${c.data.risk} · top-10 = ${pct(c.data.top10_share, 1)}` : ""} tone={c.data?.risk === "HIGH" ? "danger" : c.data?.risk === "MODERATE" ? "warn" : "ok"} />
      <Stat label="Duplicate exposure" value={d.data ? usd(d.data.total_exposure, true) : "…"} sub={d.data ? `${d.data.exact.length} exact · ${d.data.probable.length} probable` : ""} tone="warn" />
      <Stat label="No-PO (maverick) spend" value={i.data ? pct(i.data.maverick_spend.share_of_spend, 1) : "…"} sub={i.data ? usd(i.data.maverick_spend.amount, true) : ""} />
      <Stat label="Unusual spend alerts" value={a.data ? a.data.invoice_outliers.length : "…"} sub="invoices vs vendor's own history" tone="warn" />
    </div>
    <div className="grid xl:grid-cols-3 gap-4 mb-4">
      <Card title="Top 10 vendors" className="xl:col-span-2"><ResponsiveContainer width="100%" height={280}><BarChart data={s.data.top}><XAxis dataKey="name" tick={{ fontSize: 9, fill: "#94a3b8" }} interval={0} angle={-25} textAnchor="end" height={70} /><YAxis tickFormatter={x => usd(x, true)} tick={{ fontSize: 10, fill: "#94a3b8" }} />
        <Tooltip {...tooltipStyle} formatter={(x: any) => usd(x)} /><Bar dataKey="spend" fill="#5eead4" radius={[4, 4, 0, 0]} /></BarChart></ResponsiveContainer></Card>
      <Card title="Category-wise expenditure"><ResponsiveContainer width="100%" height={280}><PieChart><Pie data={s.data.categories} dataKey="spend" nameKey="category" outerRadius={95} innerRadius={50}>{s.data.categories.map((_: any, k: number) => <Cell key={k} fill={PALETTE[k % PALETTE.length]} />)}</Pie><Tooltip {...tooltipStyle} formatter={(x: any) => usd(x)} /><Legend wrapperStyle={{ fontSize: 10 }} /></PieChart></ResponsiveContainer></Card>
      <Card title="Monthly spend" className="xl:col-span-2"><ResponsiveContainer width="100%" height={240}><LineChart data={s.data.monthly}><CartesianGrid stroke="rgba(255,255,255,.06)" /><XAxis dataKey="month" tick={{ fontSize: 10, fill: "#94a3b8" }} /><YAxis tickFormatter={x => usd(x, true)} tick={{ fontSize: 10, fill: "#94a3b8" }} /><Tooltip {...tooltipStyle} formatter={(x: any) => usd(x)} /><Line dataKey="spend" stroke="#818cf8" dot={false} /></LineChart></ResponsiveContainer></Card>
      <Card title="Vendor concentration (Lorenz)">{c.data ? <><ResponsiveContainer width="100%" height={200}><AreaChart data={c.data.lorenz}><XAxis dataKey="vendor_pct" unit="%" tick={{ fontSize: 10, fill: "#94a3b8" }} /><YAxis unit="%" tick={{ fontSize: 10, fill: "#94a3b8" }} /><Tooltip {...tooltipStyle} /><Area dataKey="spend_pct" stroke="#fbbf24" fill="#fbbf2433" name="cumulative spend" /></AreaChart></ResponsiveContainer>
        <p className="text-xs text-slate-400">{c.data.vendors_for_80pct} of {c.data.vendors} vendors account for 80% of spend</p></> : <Loading />}</Card>
    </div>
    <div className="grid xl:grid-cols-2 gap-4 mb-4">
      <Card title="Unusual spending alerts">{a.data && <Table rows={a.data.invoice_outliers.slice(0, 12)} cols={[{ key: "vendor", label: "Vendor" }, { key: "invoice_number", label: "Invoice" }, { key: "month", label: "Month" }, { key: "amount", label: "Amount", align: "right", render: r => usd(r.amount) },
        { key: "multiple_of_baseline", label: "× median", align: "right", render: r => `${r.multiple_of_baseline}×` }, { key: "robust_z", label: "z", align: "right" }]} />}</Card>
      <Card title="Duplicate invoice candidates">{d.data && <Table rows={[...d.data.exact, ...d.data.probable].sort((x: any, y: any) => y.exposure - x.exposure).slice(0, 12)} cols={[{ key: "type", label: "Type", render: r => <Badge color={r.type === "EXACT" ? "#f87171" : "#fbbf24"}>{r.type}</Badge> }, { key: "vendor", label: "Vendor" },
        { key: "invoice_ids", label: "Invoice ids", render: r => r.invoice_ids.join(", ") }, { key: "exposure", label: "Exposure", align: "right", render: r => usd(r.exposure) }]} />}</Card>
      <Card title="Quarter-over-quarter spend">{q.data && <Table rows={q.data} cols={[{ key: "period", label: "Quarter" }, { key: "spend", label: "Spend", align: "right", render: r => usd(r.spend) }, { key: "change_pct", label: "QoQ", align: "right", render: r => r.change_pct == null ? "–" : <span className={r.change_pct > 15 ? "text-warn" : ""}>{r.change_pct.toFixed(1)}%</span> }]} />}</Card>
      <Card title="Procurement inefficiencies">{i.data && <div className="text-sm space-y-2"><div>Maverick spend: <b>{usd(i.data.maverick_spend.amount)}</b> ({pct(i.data.maverick_spend.share_of_spend, 1)}) across {num(i.data.maverick_spend.invoices)} no-PO invoices · late-payment rate {pct(i.data.late_payment_rate, 1)}</div>
        <Table rows={i.data.tail_fragmentation.slice(0, 6)} cols={[{ key: "category", label: "Category" }, { key: "vendors", label: "Vendors", align: "right" }, { key: "tail_vendors", label: "Tail (<1%)", align: "right" }, { key: "tail_spend_share", label: "Tail share", align: "right", render: r => pct(r.tail_spend_share, 1) },
          { key: "consolidation_candidate", label: "Consolidate?", render: r => r.consolidation_candidate ? <Badge color="#fbbf24">candidate</Badge> : "–" }]} /></div>}</Card>
    </div>
    <Card title="Lowest-scoring vendors (on-time delivery + defect rate)">{p.data && <Table rows={p.data} cols={[{ key: "name", label: "Vendor" }, { key: "category", label: "Category" }, { key: "tier", label: "Tier" }, { key: "spend", label: "Spend", align: "right", render: r => usd(r.spend) }, { key: "on_time_rate", label: "On-time", align: "right", render: r => pct(r.on_time_rate, 0) }, { key: "defect_rate", label: "Defects", align: "right", render: r => pct(r.defect_rate, 1) }, { key: "score", label: "Score", align: "right" }]} />}</Card></>);
}
