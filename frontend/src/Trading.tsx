import { useEffect, useState } from "react";
import { api } from "./api";
import { Banner, Details, EXIT, Kpi, Kpis, Meter, Pnl, RULE, inr, ist, num, option, plain } from "./ui";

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

const istDay = (iso: string) => new Date(iso).toLocaleDateString("en-CA", { timeZone: "Asia/Kolkata" });

/** Dashboard: today's money, the kill switch and open trades. Everything else is one click away. */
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
    const reason = prompt(on ? "Why are you stopping all new trades?" : "Why are you allowing trades again?");
    if (!reason) return;
    try {
      await api("/api/trading/kill-switch", { method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ active: on, reason }) });
      setErr(""); load();
    } catch (e) { setErr(String(e)); }
  };
  const close = async (id: string) => {
    if (!confirm("Close this paper trade now at the current price?")) return;
    try { await api(`/api/trading/trades/${id}/close`, { method: "POST" }); setErr(""); }
    catch (e) { setErr(String(e)); }
  };
  if (!s) return <div className="card empty">Loading paper trading…</div>;
  const ks = s.kill_switch;
  const lossUsed = Math.max(0, -(s.day_pnl ?? 0));
  const limit = s.daily_loss_limit ?? 0;
  const equity = (s.capital ?? 0) + (s.day_pnl ?? 0);
  const today = istDay(new Date().toISOString());
  const closedToday = trades.filter(t => t.exit_ts && istDay(t.exit_ts) === today);
  const cooling = !!s.cooldown_until && new Date(s.cooldown_until) > new Date();
  return (
    <>
      {ks.active && <Banner tone="bad"><b>Trading stopped (kill switch).</b> {ks.reason}{ks.ts ? ` · since ${ist(ks.ts)}` : ""}.
        No new trades will be taken.</Banner>}
      {s.stale && <Banner tone="warn"><b>The trading engine is not running.</b> The numbers below may be old.</Banner>}
      {s.data_blocked && <Banner tone="warn"><b>Market data has a problem,</b> so new trades are paused until it recovers.</Banner>}
      {cooling && <Banner tone="warn"><b>Paused after {s.consecutive_losses} losses in a row</b> until {ist(s.cooldown_until)}.</Banner>}

      <section className="card">
        <div className="section-head">
          <h2>Today</h2>
          <span className="muted" style={{ fontSize: 12.5 }}>Paper money only, no real orders</span>
          {canOperate && <div className="right">
            <button className={ks.active ? "" : "btn-danger"} onClick={toggleKill}
              title={ks.active ? "Allow new trades again" : "Stop all new trades immediately"}>
              {ks.active ? "Resume trading" : "Stop all trading"}</button>
          </div>}
        </div>
        <Kpis>
          <Kpi label="Today's profit / loss" sub={`${closedToday.length} closed trade${closedToday.length === 1 ? "" : "s"} today`}>
            <Pnl v={s.day_pnl} /></Kpi>
          <Kpi label="Account value" sub={`Started with ₹${inr(s.capital)}`}>₹{inr(equity)}</Kpi>
          <Kpi label="Daily loss limit" sub={lossUsed > 0 ? `₹${inr(lossUsed)} of ₹${inr(limit)} used` : `Trading stops at −₹${inr(limit)}`}>
            −₹{inr(limit)}<Meter used={lossUsed} max={limit} /></Kpi>
          <Kpi label="Open trades" sub={`Max ${s.max_positions ?? "—"} at a time`}>
            {s.open_positions.length} / {s.max_positions ?? "—"}</Kpi>
        </Kpis>
        {err && <div style={{ marginTop: 12 }}><Banner tone="bad">{err}</Banner></div>}
        <Details title="More numbers" hint="booked vs open profit, money in use, losing streak">
          <Kpis>
            <Kpi label="Booked profit (closed trades)"><Pnl v={s.realized_today} /></Kpi>
            <Kpi label="Open profit (not booked yet)"><Pnl v={s.unrealized} /></Kpi>
            <Kpi label="Money in open trades">₹{inr(s.capital_in_use)}</Kpi>
            <Kpi label="Money free to use">₹{inr(s.available_capital)}</Kpi>
            <Kpi label="Losses in a row">{s.consecutive_losses ?? 0}</Kpi>
          </Kpis>
        </Details>
      </section>

      <section className="card">
        <div className="section-head"><h2>Open trades</h2>
          <div className="right"><a href="#trades" style={{ fontSize: 13 }}>All trades →</a></div></div>
        {s.open_positions.length === 0 ? <div className="empty">No open trades right now.</div> : (
          <table className="stack">
            <thead><tr><th>Option</th><th className="num-r">Qty</th><th className="num-r">Bought at</th><th className="num-r">Now</th>
              <th className="num-r">Profit / loss</th><th className="num-r">Stop-loss</th><th className="num-r">Target</th><th /></tr></thead>
            <tbody>{s.open_positions.map(p => (
              <tr key={p.trade_id}>
                <td className="stack-title nowrap" title={p.symbol}><b>{option(p.symbol).name}</b><div className="muted" style={{ fontSize: 12 }}>since {ist(p.entry_ts)}</div></td>
                <td data-l="Qty" className="num-r">{p.qty_open}</td>
                <td data-l="Bought at" className="num-r">₹{num(p.entry_price)}</td>
                <td data-l="Now" className="num-r">₹{num(p.bid)}</td>
                <td data-l="Profit / loss" className="num-r"><Pnl v={p.unrealized} /></td>
                <td data-l="Stop-loss" className="num-r">₹{num(p.stop)}{p.trailing_active && <div className="muted" style={{ fontSize: 11 }}>trailing</div>}</td>
                <td data-l="Target" className="num-r">₹{num(p.t1_done ? p.target2 : p.target1)}
                  <div className="muted" style={{ fontSize: 11 }}>{p.t1_done ? "first target done" : "first target"}</div></td>
                <td>{canOperate && <button onClick={() => close(p.trade_id)}>Close</button>}</td>
              </tr>))}</tbody>
          </table>)}
        <Details title="Closed today" hint={`${closedToday.length} trade${closedToday.length === 1 ? "" : "s"}`}>
          {closedToday.length === 0 ? <div className="empty">No trades closed today.</div> : (
            <table className="stack">
              <thead><tr><th>Option</th><th className="num-r">Bought</th><th className="num-r">Sold</th><th>Why it closed</th>
                <th className="num-r">Profit / loss</th><th>Closed</th></tr></thead>
              <tbody>{closedToday.map(t => (
                <tr key={t.id}><td className="stack-title nowrap" title={t.symbol}>{option(t.symbol).name}</td><td data-l="Bought" className="num-r">₹{num(t.entry_price)}</td>
                  <td data-l="Sold" className="num-r">₹{num(t.exit_price)}</td><td data-l="Why it closed">{plain(EXIT, t.exit_reason)}</td>
                  <td data-l="Profit / loss" className="num-r"><Pnl v={t.realized_pnl} /></td><td data-l="Closed">{t.exit_ts ? ist(t.exit_ts) : ""}</td></tr>))}</tbody>
            </table>)}
        </Details>
        <Details title="Trades the safety rules blocked" hint={risk.length ? `${risk.length} recent` : "none"}>
          {risk.length === 0 ? <div className="empty">Nothing blocked.</div> : risk.map((e, i) => (
            <div key={i} style={{ fontSize: 13, marginBottom: 6 }}>
              <span className="muted">{ist(e.ts)}</span> <b>{plain(RULE, e.rule)}</b>
              <span className="muted"> · {e.detail}</span>
            </div>))}
        </Details>
      </section>
    </>
  );
}
