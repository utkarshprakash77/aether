"use client";
import { useState } from "react";
import { useRouter } from "next/navigation";
import { api, setSession } from "@/lib/api";
export default function Login() {
  const r = useRouter(); const [u, setU] = useState(""); const [p, setP] = useState(""); const [err, setErr] = useState(""); const [busy, setBusy] = useState(false);
  async function submit(e: React.FormEvent) { e.preventDefault(); setBusy(true); setErr("");
    try { const j = await api("/api/auth/login", { method: "POST", body: { username: u, password: p } }); setSession(j.access_token, { username: j.username, role: j.role }); r.replace("/"); }
    catch (x: any) { setErr(x.message); } finally { setBusy(false); } }
  return (<div className="min-h-screen grid place-items-center"><form onSubmit={submit} className="glass p-8 w-[360px] space-y-4">
    <div><div className="text-2xl font-bold text-white">AETHER</div><div className="text-xs text-slate-400">Enterprise AI Intelligence &amp; Risk Platform</div></div>
    <input aria-label="username" className="input w-full" placeholder="Username" value={u} onChange={e => setU(e.target.value)} autoFocus />
    <input aria-label="password" className="input w-full" type="password" placeholder="Password" value={p} onChange={e => setP(e.target.value)} />
    {err && <div role="alert" className="text-danger text-sm">{err}</div>}
    <button className="btn btn-primary w-full" disabled={busy || !u || !p}>{busy ? "Signing in…" : "Sign in"}</button>
    <p className="text-[11px] text-slate-500">Synthetic data only. Accounts are created by the bootstrap script.</p></form></div>);
}
