import { useEffect, useState } from "react";
import { api } from "./api";

type Pos = { trade_id: string; symbol: string; direction: string; qty_open: number; initial_qty: number;
  entry_price: number; stop: number; target1: number; target2: number; t1_done: boolean; trailing_active: boolean;
  bid: number | null; unrealized: number | null; entry_ts: string };
type Kill = { active: boolean; reason?: string; by?: string | null; auto?: boolean; ts?: string };
type State = { capital?: number; realized_today?: number; unrealized?: number; day_pnl?: number;
  daily_loss_limit?: number; capital_in_use?: number; available_capital?: number; consecutive_losses?: number;
  cooldown_until?: string | null; data_blocked?: boolean; max_positions?: number; open_positions: Pos[];
  kill_switch: Kill; ts?: string; stale?: boolean };
type Trade = { id: string; status: string; symbol: string; direction: string; initial_qty: number; entry_price: number;
  exit_price: number | null; entry_ts: string; exit_ts: string | null; exit_reason: string | null;
  charges: number; realized_pnl: number };
type RiskEv = { ts: string; rule: string; action: string; detail: string };

const card = { background: "#171a21", borderRadius: 8, padding: 16, marginBottom: 16 } as const;
const ist = (iso: string) => new Date(iso).toLocaleTimeString("en-IN", { timeZone: "Asia/Kolkata" });
const inr = (v?: number | null) => v == null ? "—" : v.toLocaleString("en-IN", { maximumFractionDigits: 0 });
const pnl = (v?: number | null) => <span style={{ color: (v ?? 0) >= 0 ? "#4ade80" : "#f87171" }}>{v == null ? "—" : `${v >= 0 ? "+" : ""}${inr(v)}`}</span>;

function Stat({ label, children }: { label: string; children: React.ReactNode }) {
  return <div><div style={{ fontSize: 12, opacity: 0.6 }}>{label}</div><div style={{ fontSize: 18, fontWeight: 600 }}>{children}</div></div>;
}

export function TradingPanel({ canOperate }: { canOperate: boolean }) {
  const [s, setS] = useState<State | null>(null);
  const [trades, setTrades] = useState<Trade[]>([]);
  const [risk, setRisk] = useState<RiskEv[]>([]);
  const [err, setErr] = useState("");
  const load = () => {
    api<State>("/api/trading/state").then(setS).catch(() => {});
    api<Trade[]>("/api/trading/trades?status=CLOSED&limit=20").then(setTrades).catch(() => {});
    api<RiskEv[]>("/api/trading/risk-events?limit=10").then(setRisk).catch(() => {});
  };
  useEffect(() => { load(); const id = setInterval(load, 2000); return () => clearInterval(id); }, []);

  const toggleKill = async () => {
    const on = !s?.kill_switch.active;
    const reason = prompt(on ? "Reason for activating the kill switch?" : "Reason for releasing the kill switch?");
    if (!reason) return;
    try {
      await api("/api/trading/kill-switch", { method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ active: on, reason }) });
      setErr(""); load();
    } catch (e) { setErr(String(e)); }
  };
  const close = async (id: string) => {
    if (!confirm("Close this paper position at the current bid?")) return;
    try { await api(`/api/trading/trades/${id}/close`, { method: "POST" }); setErr(""); }
    catch (e) { setErr(String(e)); }
  };
  if (!s) return <div style={card}>Paper trading: waiting…</div>;
  const ks = s.kill_switch;
  return (
    <>
      <div style={{ ...card, borderLeft: `6px solid ${ks.active ? "#f87171" : "#4ade80"}` }}>
        <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 12 }}>
          <div style={{ fontWeight: 700 }}>Paper trading <span style={{ fontSize: 12, opacity: 0.6 }}>(simulated, no broker orders)</span>
            {s.stale && <span style={{ color: "#fbbf24", marginLeft: 8 }}>trader not running</span>}</div>
          {canOperate && <button onClick={toggleKill} style={{ background: ks.active ? "#374151" : "#b91c1c", color: "#fff",
            border: 0, borderRadius: 6, padding: "6px 14px", cursor: "pointer" }}>
            {ks.active ? "Release kill switch" : "KILL SWITCH"}</button>}
        </div>
        {ks.active && <div style={{ color: "#f87171", marginBottom: 12 }}>
          Kill switch ON{ks.auto ? " (automatic)" : ""}: {ks.reason}{ks.ts ? ` · ${ist(ks.ts)}` : ""}. New entries blocked.</div>}
        {s.data_blocked && <div style={{ color: "#fbbf24", marginBottom: 12 }}>Market data unhealthy: new entries blocked.</div>}
        {s.cooldown_until && new Date(s.cooldown_until) > new Date() &&
          <div style={{ color: "#fbbf24", marginBottom: 12 }}>Loss cooldown until {ist(s.cooldown_until)}</div>}
        <div style={{ display: "flex", gap: 32, flexWrap: "wrap" }}>
          <Stat label="Day P&L">{pnl(s.day_pnl)}</Stat>
          <Stat label="Realized">{pnl(s.realized_today)}</Stat>
          <Stat label="Unrealized">{pnl(s.unrealized)}</Stat>
          <Stat label="Daily loss limit">−{inr(s.daily_loss_limit)}</Stat>
          <Stat label="Capital">{inr(s.capital)}</Stat>
          <Stat label="In use / available">{inr(s.capital_in_use)} / {inr(s.available_capital)}</Stat>
          <Stat label="Positions">{s.open_positions.length} / {s.max_positions ?? "—"}</Stat>
          <Stat label="Losses in a row">{s.consecutive_losses ?? 0}</Stat>
        </div>
        {err && <div style={{ color: "#f87171", marginTop: 8 }}>{err}</div>}
      </div>

      <div style={card}>
        <div style={{ fontWeight: 700, marginBottom: 8 }}>Open positions</div>
        {s.open_positions.length === 0 ? <div style={{ opacity: 0.6 }}>None</div> : (
          <table style={{ width: "100%", fontSize: 13 }}>
            <thead><tr style={{ textAlign: "left", opacity: 0.6 }}><th>Contract</th><th>Qty</th><th>Entry</th><th>Bid</th>
              <th>Stop</th><th>T1</th><th>T2</th><th>P&L</th><th>Since</th><th /></tr></thead>
            <tbody>{s.open_positions.map(p => (
              <tr key={p.trade_id}>
                <td>{p.symbol}</td><td>{p.qty_open}/{p.initial_qty}</td><td>{p.entry_price.toFixed(2)}</td>
                <td>{p.bid?.toFixed(2) ?? "—"}</td>
                <td>{p.stop.toFixed(2)}{p.trailing_active ? " (trail)" : ""}</td>
                <td>{p.target1.toFixed(2)}{p.t1_done ? " ✓" : ""}</td><td>{p.target2.toFixed(2)}</td>
                <td>{pnl(p.unrealized)}</td><td>{ist(p.entry_ts)}</td>
                <td>{canOperate && <button onClick={() => close(p.trade_id)}>Close</button>}</td>
              </tr>))}</tbody>
          </table>)}
      </div>

      <div style={{ display: "flex", gap: 16, flexWrap: "wrap" }}>
        <div style={{ ...card, flex: 2, minWidth: 420 }}>
          <div style={{ fontWeight: 700, marginBottom: 8 }}>Closed trades</div>
          {trades.length === 0 ? <div style={{ opacity: 0.6 }}>None yet</div> : (
            <table style={{ width: "100%", fontSize: 13 }}>
              <thead><tr style={{ textAlign: "left", opacity: 0.6 }}><th>Contract</th><th>Qty</th><th>Entry</th><th>Exit</th>
                <th>Reason</th><th>Charges</th><th>Net P&L</th><th>Closed</th></tr></thead>
              <tbody>{trades.map(t => (
                <tr key={t.id}><td>{t.symbol}</td><td>{t.initial_qty}</td><td>{t.entry_price.toFixed(2)}</td>
                  <td>{t.exit_price?.toFixed(2) ?? "—"}</td><td>{t.exit_reason}</td><td>{t.charges.toFixed(0)}</td>
                  <td>{pnl(t.realized_pnl)}</td><td>{t.exit_ts ? ist(t.exit_ts) : ""}</td></tr>))}</tbody>
            </table>)}
        </div>
        <div style={{ ...card, flex: 1, minWidth: 280 }}>
          <div style={{ fontWeight: 700, marginBottom: 8 }}>Risk events</div>
          {risk.length === 0 ? <div style={{ opacity: 0.6 }}>None</div> : risk.map((e, i) => (
            <div key={i} style={{ fontSize: 12, marginBottom: 6 }}>
              <span style={{ opacity: 0.6 }}>{ist(e.ts)}</span> <b>{e.rule}</b> · {e.action}<div style={{ opacity: 0.8 }}>{e.detail}</div>
            </div>))}
        </div>
      </div>
    </>
  );
}
