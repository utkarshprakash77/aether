"use client";
import { motion } from "framer-motion";
import { ReactNode } from "react";
export const RISK_COLOR: Record<string, string> = { LOW: "#4ade80", MEDIUM: "#fbbf24", HIGH: "#fb923c", CRITICAL: "#f87171", UNSCORED: "#64748b" };
export const PALETTE = ["#5eead4", "#818cf8", "#fbbf24", "#f472b6", "#38bdf8", "#a3e635", "#fb923c", "#c084fc", "#94a3b8", "#f87171"];

export function Card({ title, right, children, className = "" }: { title?: string; right?: ReactNode; children: ReactNode; className?: string }) {
  return (<motion.section initial={{ opacity: 0, y: 8 }} animate={{ opacity: 1, y: 0 }} transition={{ duration: .25 }} className={`glass p-4 ${className}`}>
    {(title || right) && <header className="flex items-center justify-between mb-3"><h3 className="text-sm font-semibold text-slate-100">{title}</h3><div>{right}</div></header>}{children}</motion.section>);
}
export function Stat({ label, value, sub, tone }: { label: string; value: ReactNode; sub?: ReactNode; tone?: "ok" | "warn" | "danger" }) {
  const c = tone === "danger" ? "text-danger" : tone === "warn" ? "text-warn" : tone === "ok" ? "text-ok" : "text-white";
  return (<div className="glass p-4" data-testid={`stat-${label.toLowerCase().replace(/[^a-z]+/g, "-")}`}><div className="text-[11px] uppercase tracking-wider text-slate-400">{label}</div><div className={`text-2xl font-semibold mt-1 ${c}`}>{value}</div>{sub && <div className="text-xs text-slate-400 mt-1">{sub}</div>}</div>);
}
export function Badge({ children, color }: { children: ReactNode; color?: string }) {
  const c = color || RISK_COLOR[String(children)] || "#94a3b8";
  return <span className="inline-block px-2 py-0.5 rounded-full text-[11px] font-medium border whitespace-nowrap shrink-0" style={{ color: c, borderColor: c + "66", background: c + "1a" }}>{children}</span>;
}
export function Table({ cols, rows, onRow, empty = "No data" }: { cols: { key: string; label: string; render?: (r: any) => ReactNode; align?: "right" }[]; rows: any[]; onRow?: (r: any) => void; empty?: string }) {
  return (<div className="overflow-auto max-h-[460px]"><table className="w-full"><thead className="sticky top-0 bg-ink-900/95"><tr>{cols.map(c => <th key={c.key} className={`th ${c.align === "right" ? "text-right" : ""}`}>{c.label}</th>)}</tr></thead>
    <tbody>{rows.length === 0 && <tr><td className="td text-slate-500" colSpan={cols.length}>{empty}</td></tr>}
      {rows.map((r, i) => (<tr key={i} onClick={() => onRow?.(r)} className={onRow ? "cursor-pointer hover:bg-white/5" : ""}>{cols.map(c => <td key={c.key} className={`td ${c.align === "right" ? "text-right tabular-nums" : ""}`}>{c.render ? c.render(r) : String(r[c.key] ?? "–")}</td>)}</tr>))}</tbody></table></div>);
}
export const Loading = () => <div className="text-slate-400 text-sm p-6 animate-pulse">Loading…</div>;
export const ErrorBox = ({ msg }: { msg: string }) => <div className="glass p-4 text-danger text-sm" role="alert">{msg}</div>;
export function PageHeader({ title, sub, right }: { title: string; sub?: string; right?: ReactNode }) {
  return <div className="flex items-end justify-between mb-5"><div><h1 className="text-xl font-semibold text-white">{title}</h1>{sub && <p className="text-sm text-slate-400 mt-0.5">{sub}</p>}</div>{right}</div>;
}
export const tooltipStyle = { contentStyle: { background: "#0e1526", border: "1px solid rgba(255,255,255,.12)", borderRadius: 8, fontSize: 12 }, labelStyle: { color: "#cbd5e1" } };
