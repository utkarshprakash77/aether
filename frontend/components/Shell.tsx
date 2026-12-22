"use client";
import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { ReactNode, useEffect, useState } from "react";
import { clearSession, getToken, getUser } from "@/lib/api";
const NAV = [["/", "Executive Overview"], ["/fraud", "Fraud Intelligence"], ["/vendors", "Vendor Intelligence"], ["/agents", "Agent Command Center"], ["/analytics", "LLM Analytics"], ["/pipeline", "Pipeline Monitor"]];
export default function Shell({ children }: { children: ReactNode }) {
  const path = usePathname(); const router = useRouter(); const [user, setUser] = useState<any>(null); const [ready, setReady] = useState(false);
  useEffect(() => { if (path === "/login") { setReady(false); return; } if (!getToken()) { router.replace("/login"); return; } setUser(getUser()); setReady(true); }, [router, path]);
  if (path === "/login") return <>{children}</>;
  if (!ready) return null;
  return (<div className="flex min-h-screen">
    <aside className="w-60 shrink-0 border-r border-white/10 bg-ink-900/60 backdrop-blur p-4 flex flex-col">
      <div className="mb-6"><div className="text-lg font-bold tracking-wide text-white">AETHER</div><div className="text-[11px] text-slate-400">Enterprise AI Intelligence &amp; Risk</div></div>
      <nav className="space-y-1 flex-1">{NAV.map(([h, l]) => <Link key={h} href={h} className={`block px-3 py-2 rounded-lg text-sm ${path === h ? "bg-accent/15 text-accent" : "text-slate-300 hover:bg-white/5"}`}>{l}</Link>)}</nav>
      <div className="text-xs text-slate-400 border-t border-white/10 pt-3"><div className="text-slate-200">{user?.username}</div><div>{user?.role}</div>
        <button className="btn mt-2 w-full" onClick={() => { clearSession(); router.replace("/login"); }}>Sign out</button><div className="mt-3 text-[10px] text-slate-500">Synthetic data only</div></div>
    </aside><main className="flex-1 p-6 overflow-x-hidden max-w-[1500px]">{children}</main></div>);
}
