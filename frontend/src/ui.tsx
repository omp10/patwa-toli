import type { CSSProperties, ReactNode } from "react";

export const card: CSSProperties = { background: "#171a21", borderRadius: 8, padding: 16, marginBottom: 16 };
export const GOOD = "#4ade80", BAD = "#f87171", WARN = "#fbbf24", MUTED = "#888";
export const ist = (iso?: string | null) => iso ? new Date(iso).toLocaleTimeString("en-IN", { timeZone: "Asia/Kolkata" }) : "—";
export const istDT = (iso?: string | null) => iso ? new Date(iso).toLocaleString("en-IN", { timeZone: "Asia/Kolkata",
  day: "2-digit", month: "short", hour: "2-digit", minute: "2-digit" }) : "—";
export const num = (v?: number | null, d = 2) => v == null ? "—" : v.toLocaleString("en-IN", { maximumFractionDigits: d });
export const inr = (v?: number | null) => num(v, 0);
export const mins = (a: string, b?: string | null) => {
  const m = Math.round(((b ? Date.parse(b) : Date.now()) - Date.parse(a)) / 60000);
  return m < 60 ? `${m}m` : `${Math.floor(m / 60)}h ${m % 60}m`;
};

export function Pnl({ v }: { v?: number | null }) {
  if (v == null) return <span>—</span>;
  return <span style={{ color: v >= 0 ? GOOD : BAD }}>{v >= 0 ? "▲ +" : "▼ "}{inr(v)}</span>;
}

export function Stat({ label, children, hint }: { label: string; children: ReactNode; hint?: string }) {
  return (
    <div title={hint} style={{ minWidth: 120 }}>
      <div style={{ fontSize: 12, opacity: 0.6 }}>{label}</div>
      <div style={{ fontSize: 20, fontWeight: 600 }}>{children}</div>
    </div>
  );
}

export const table: CSSProperties = { width: "100%", fontSize: 13, borderCollapse: "collapse" };
export const th: CSSProperties = { textAlign: "left", opacity: 0.6, fontWeight: 500, padding: "4px 6px", borderBottom: "1px solid #2a2f3a" };
export const td: CSSProperties = { padding: "4px 6px", borderBottom: "1px solid #1f232c" };
export const btn: CSSProperties = { background: "#262a33", color: "#e6e6e6", border: "1px solid #3a3f4a", borderRadius: 6,
  padding: "4px 10px", cursor: "pointer" };
export const input: CSSProperties = { background: "#0f1115", color: "#e6e6e6", border: "1px solid #3a3f4a", borderRadius: 4,
  padding: "4px 6px" };
