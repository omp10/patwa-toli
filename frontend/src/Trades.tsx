import { useEffect, useState } from "react";
import { api } from "./api";
import { BAD, GOOD, Pnl, btn, inr, istDT, mins, num, table, td, th } from "./ui";

type Trade = { id: string; status: string; symbol: string; direction: string; initial_qty: number; qty_open: number;
  entry_price: number; entry_ts: string; stop_loss: number; initial_stop: number; target1: number; target2: number;
  exit_price: number | null; exit_ts: string | null; exit_reason: string | null; gross_pnl: number; charges: number;
  realized_pnl: number; strategy_version: string; decision_id: string | null };
type Pos = { trade_id: string; bid: number | null; unrealized: number | null; trailing_active: boolean; stop: number };
type Detail = Trade & { sizing: Record<string, unknown>;
  orders: { id: string; ts: string; side: string; purpose: string; requested_qty: number; filled_qty: number;
    avg_price: number | null; status: string; reject_reason: string | null; slippage: number;
    costs: { total?: number }; quote: { bid?: number; ask?: number; ltp?: number }; latency_ms: number }[];
  events: { ts: string; event: string; detail: Record<string, unknown> }[] };

function TradeDetail({ id, close }: { id: string; close: () => void }) {
  const [d, setD] = useState<Detail | null>(null);
  useEffect(() => { api<Detail>(`/api/trading/trades/${id}`).then(setD).catch(() => {}); }, [id]);
  return (
    <div onClick={close} style={{ position: "fixed", inset: 0, background: "#000a", display: "flex",
      justifyContent: "center", alignItems: "flex-start", padding: 40, overflow: "auto", zIndex: 5 }}>
      <div onClick={e => e.stopPropagation()} className="card" style={{ maxWidth: 1000, width: "100%" }}>
        {!d ? "Loading…" : <>
          <div style={{ display: "flex", justifyContent: "space-between" }}>
            <div><b style={{ fontSize: 18 }}>{d.symbol}</b> · BUY {d.direction} · {d.status}
              <div style={{ fontSize: 12, opacity: 0.6 }}>Trade {d.id} · strategy {d.strategy_version}
                {d.decision_id && ` · decision ${d.decision_id}`}</div></div>
            <button style={btn} onClick={close}>Close</button>
          </div>
          <div style={{ display: "flex", gap: 24, flexWrap: "wrap", margin: "12px 0" }}>
            <div>Entry <b>{num(d.entry_price)}</b> × {d.initial_qty}</div>
            <div>Exit <b>{num(d.exit_price)}</b> {d.exit_reason && `(${d.exit_reason})`}</div>
            <div>Gross <Pnl v={d.gross_pnl} /></div><div>Charges {num(d.charges)}</div>
            <div>Net <Pnl v={d.realized_pnl} /></div>
          </div>
          <b>Orders</b>
          <table style={table}><thead><tr>{["Time", "Side", "Purpose", "Qty", "Fill", "Status", "Book bid/ask", "Slippage", "Costs"]
            .map(h => <th key={h} style={th}>{h}</th>)}</tr></thead>
            <tbody>{d.orders.map(o => <tr key={o.id}>
              <td style={td}>{istDT(o.ts)}</td><td style={td}>{o.side}</td><td style={td}>{o.purpose}</td>
              <td style={td}>{o.filled_qty}/{o.requested_qty}</td><td style={td}>{num(o.avg_price)}</td>
              <td style={{ ...td, color: o.status === "REJECTED" ? BAD : undefined }}>{o.status}{o.reject_reason && `: ${o.reject_reason}`}</td>
              <td style={td}>{num(o.quote?.bid)} / {num(o.quote?.ask)}</td><td style={td}>{num(o.slippage)}</td>
              <td style={td}>{num(o.costs?.total)}</td></tr>)}</tbody></table>
          <b style={{ display: "block", marginTop: 12 }}>Timeline</b>
          {d.events.map((e, i) => <div key={i} style={{ fontSize: 12, padding: "3px 0", borderBottom: "1px solid var(--border)" }}>
            <span style={{ opacity: 0.6 }}>{istDT(e.ts)}</span> <b>{e.event}</b>{" "}
            <span style={{ opacity: 0.8 }}>{Object.entries(e.detail).filter(([, v]) => v !== null && v !== "")
              .map(([k, v]) => `${k}: ${typeof v === "object" ? JSON.stringify(v) : v}`).join(" · ")}</span></div>)}
        </>}
      </div>
    </div>
  );
}

/** SOW 11.7 trade management panel: every paper trade, open and closed. */
export function TradesPage() {
  const [trades, setTrades] = useState<Trade[]>([]);
  const [pos, setPos] = useState<Record<string, Pos>>({});
  const [status, setStatus] = useState("");
  const [open, setOpen] = useState<string | null>(null);
  useEffect(() => {
    const load = () => {
      api<Trade[]>(`/api/trading/trades?limit=200${status ? `&status=${status}` : ""}`).then(setTrades).catch(() => {});
      api<{ open_positions: Pos[] }>("/api/trading/state")
        .then(s => setPos(Object.fromEntries(s.open_positions.map(p => [p.trade_id, p])))).catch(() => {});
    };
    load();
    const id = setInterval(load, 3000);
    return () => clearInterval(id);
  }, [status]);
  return (
    <div className="card" style={{ overflowX: "auto" }}>
      <div style={{ display: "flex", justifyContent: "space-between", marginBottom: 8 }}>
        <b>Paper trades</b>
        <select style={btn} value={status} onChange={e => setStatus(e.target.value)}>
          <option value="">All</option><option value="OPEN">Open</option><option value="CLOSED">Closed</option></select>
      </div>
      {trades.length === 0 ? <div style={{ opacity: 0.6 }}>No trades yet</div> : (
        <table style={table}>
          <thead><tr>{["Trade", "Entry time", "Contract", "Entry", "Current", "Qty", "Entry value", "Stop", "T1", "T2",
            "Trailing", "Unrealized", "Realized", "Duration", "Status", "Exit reason"].map(h => <th key={h} style={th}>{h}</th>)}</tr></thead>
          <tbody>{trades.map(t => {
            const p = pos[t.id];
            return <tr key={t.id} onClick={() => setOpen(t.id)} style={{ cursor: "pointer" }}>
              <td style={{ ...td, fontFamily: "monospace" }}>{t.id.slice(0, 8)}</td>
              <td style={td}>{istDT(t.entry_ts)}</td><td style={td}>{t.symbol}</td>
              <td style={td}>{num(t.entry_price)}</td>
              <td style={td}>{t.status === "OPEN" ? num(p?.bid) : num(t.exit_price)}</td>
              <td style={td}>{t.status === "OPEN" ? `${t.qty_open}/${t.initial_qty}` : t.initial_qty}</td>
              <td style={td}>{inr(t.entry_price * t.initial_qty)}</td>
              <td style={td}>{num(p?.stop ?? t.stop_loss)}</td><td style={td}>{num(t.target1)}</td><td style={td}>{num(t.target2)}</td>
              <td style={td}>{p?.trailing_active ? "active" : "—"}</td>
              <td style={td}>{t.status === "OPEN" ? <Pnl v={p?.unrealized} /> : "—"}</td>
              <td style={td}><Pnl v={t.realized_pnl} /></td>
              <td style={td}>{mins(t.entry_ts, t.exit_ts)}</td>
              <td style={{ ...td, color: t.status === "OPEN" ? GOOD : undefined }}>{t.status}</td>
              <td style={td}>{t.exit_reason ?? "—"}</td></tr>;
          })}</tbody>
        </table>)}
      {open && <TradeDetail id={open} close={() => setOpen(null)} />}
    </div>
  );
}
