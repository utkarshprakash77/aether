export type Row = Record<string, any>;
const KEY = "aether_token";
export const getToken = () => (typeof window === "undefined" ? null : sessionStorage.getItem(KEY));
export const setSession = (t: string, u: Row) => { sessionStorage.setItem(KEY, t); sessionStorage.setItem("aether_user", JSON.stringify(u)); };
export const clearSession = () => { sessionStorage.removeItem(KEY); sessionStorage.removeItem("aether_user"); };
export const getUser = (): Row | null => { try { return JSON.parse(sessionStorage.getItem("aether_user") || "null"); } catch { return null; } };

export class ApiError extends Error { constructor(public status: number, msg: string) { super(msg); } }

export async function api<T = any>(path: string, opts: { method?: string; body?: unknown; raw?: boolean } = {}): Promise<T> {
  const r = await fetch(path, { method: opts.method || "GET", headers: { ...(opts.body ? { "Content-Type": "application/json" } : {}), ...(getToken() ? { Authorization: `Bearer ${getToken()}` } : {}) }, body: opts.body ? JSON.stringify(opts.body) : undefined });
  if (r.status === 401 && typeof window !== "undefined" && !path.includes("/auth/login")) { clearSession(); window.location.href = "/login"; }
  if (!r.ok) { let d = r.statusText; try { const j = await r.json(); d = typeof j.detail === "string" ? j.detail : JSON.stringify(j.detail); } catch {} throw new ApiError(r.status, d); }
  return (opts.raw ? r : r.headers.get("content-type")?.includes("json") ? await r.json() : await r.text()) as T;
}

export async function download(path: string, name: string) {
  const r = await api<Response>(path, { raw: true }); const b = await r.blob(); const a = document.createElement("a");
  a.href = URL.createObjectURL(b); a.download = name; a.click(); URL.revokeObjectURL(a.href);
}
export const usd = (x: number | null | undefined, compact = false) => x == null ? "–" : compact ? new Intl.NumberFormat("en-US", { style: "currency", currency: "USD", notation: "compact", maximumFractionDigits: 1 }).format(x) : new Intl.NumberFormat("en-US", { style: "currency", currency: "USD", maximumFractionDigits: 0 }).format(x);
export const num = (x: number | null | undefined) => x == null ? "–" : new Intl.NumberFormat("en-US").format(x);
export const pct = (x: number | null | undefined, d = 2) => x == null ? "–" : `${(x * 100).toFixed(d)}%`;
