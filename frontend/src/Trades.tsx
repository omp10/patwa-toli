import { useEffect, useState } from "react";
import { api } from "./api";
import { BAD, Details, EXIT, Kpi, Kpis, Pill, Pnl, Tabs, inr, istDT, mins, num, option, plain, side } from "./ui";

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
    <div onClick={close} style={{ position: "fixed", inset: 0, background: "var(--overlay)", display: "flex",
      justifyContent: "center", alignItems: "flex-start", padding: 40, overflow: "auto", zIndex: 30 }}>
      <div onClick={e => e.stopPropagation()} className="card" style={{ maxWidth: 900, width: "100%" }}>
        {!d ? "Loading…" : <>
          <div className="section-head">
            <h2 title={d.symbol}>{option(d.symbol).name}</h2>
            <Pill tone={d.status === "OPEN" ? "good" : undefined}>{d.status === "OPEN" ? "Open" : "Closed"}</Pill>
            <span className="muted">{option(d.symbol).expiry ? `expires ${option(d.symbol).expiry}` : `Bought a ${side(d.direction)}`}</span>
            <div className="right"><button onClick={close}>Close</button></div>
          </div>
          <Kpis>
            <Kpi label="Bought at" sub={`${d.initial_qty} qty · ${istDT(d.entry_ts)}`}>₹{num(d.entry_price)}</Kpi>
            <Kpi label="Sold at" sub={d.exit_ts ? `${plain(EXIT, d.exit_reason)} · ${istDT(d.exit_ts)}` : "still open"}>
              {d.exit_price == null ? "—" : `₹${num(d.exit_price)}`}</Kpi>
            <Kpi label="Profit / loss" sub={`after ₹${inr(d.charges)} charges`}><Pnl v={d.realized_pnl} /></Kpi>
            <Kpi label="Stop-loss / targets" sub="T1 / T2">₹{num(d.initial_stop)}
              <div style={{ fontSize: 13, fontWeight: 500 }}>₹{num(d.target1)} / ₹{num(d.target2)}</div></Kpi>
          </Kpis>
          <Details title="Step by step" hint={`${d.events.length} events`} open>
            {d.events.map((e, i) => <div key={i} style={{ fontSize: 13, padding: "4px 0", borderBottom: "1px solid var(--row-border)" }}>
              <span className="muted">{istDT(e.ts)}</span> <b>{e.event.replace(/_/g, " ").toLowerCase()}</b>{" "}
              <span className="muted">{Object.entries(e.detail).filter(([, v]) => v !== null && v !== "")
                .map(([k, v]) => `${k.replace(/_/g, " ")}: ${typeof v === "object" ? JSON.stringify(v) : v}`).join(" · ")}</span></div>)}
          </Details>
          <Details title="Simulated orders" hint="fills, slippage and costs">
            <table><thead><tr>{["Time", "Buy/Sell", "Why", "Qty filled", "Price", "Status", "Bid / Ask then", "Slippage", "Costs"]
              .map(h => <th key={h}>{h}</th>)}</tr></thead>
              <tbody>{d.orders.map(o => <tr key={o.id}>
                <td>{istDT(o.ts)}</td><td>{o.side}</td><td>{o.purpose.replace(/_/g, " ")}</td>
                <td>{o.filled_qty}/{o.requested_qty}</td><td>₹{num(o.avg_price)}</td>
                <td style={{ color: o.status === "REJECTED" ? BAD : undefined }}>{o.status.toLowerCase()}{o.reject_reason && `: ${o.reject_reason}`}</td>
                <td>{num(o.quote?.bid)} / {num(o.quote?.ask)}</td><td>{num(o.slippage)}</td><td>₹{num(o.costs?.total)}</td></tr>)}</tbody></table>
          </Details>
          <div className="muted" style={{ fontSize: 11.5, marginTop: 10 }}>Trade {d.id} · strategy {d.strategy_version}
            {d.decision_id && ` · signal ${d.decision_id}`}</div>
        </>}
      </div>
    </div>
  );
}

/** Every paper trade, in plain columns; click a row for the full story. */
export function TradesPage() {
  const [trades, setTrades] = useState<Trade[]>([]);
  const [pos, setPos] = useState<Record<string, Pos>>({});
  const [status, setStatus] = useState<"" | "OPEN" | "CLOSED">("");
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
  const closed = trades.filter(t => t.status !== "OPEN");
  const wins = closed.filter(t => t.realized_pnl > 0).length;
  const net = closed.reduce((a, t) => a + t.realized_pnl, 0);
  return (
    <section className="card">
      <div className="section-head">
        <Tabs value={status} onChange={setStatus} options={[["", "All"], ["OPEN", "Open"], ["CLOSED", "Closed"]]} />
        {closed.length > 0 && <span className="right muted" style={{ fontSize: 13 }}>
          {closed.length} closed · {wins} won · net <Pnl v={net} /></span>}
      </div>
      {trades.length === 0 ? <div className="empty">No trades yet.</div> : (
        <div style={{ overflowX: "auto" }}>
          <table className="stack">
            <thead><tr><th>Bought</th><th>Option</th><th className="num-r">Qty</th><th className="num-r">Buy price</th>
              <th className="num-r">Sell / now</th><th className="num-r">Profit / loss</th><th>Result</th><th className="num-r">Held</th></tr></thead>
            <tbody>{trades.map(t => {
              const p = pos[t.id];
              const isOpen = t.status === "OPEN";
              return <tr key={t.id} className="clickable" onClick={() => setOpen(t.id)} title="Click for full details">
                <td data-l="Bought" className="nowrap">{istDT(t.entry_ts)}</td>
                <td className="stack-title nowrap" title={t.symbol}><b>{option(t.symbol).name}</b>
                  {option(t.symbol).expiry && <div className="muted" style={{ fontSize: 12 }}>expires {option(t.symbol).expiry}</div>}</td>
                <td data-l="Qty" className="num-r">{isOpen ? `${t.qty_open}/${t.initial_qty}` : t.initial_qty}</td>
                <td data-l="Buy price" className="num-r">₹{num(t.entry_price)}</td>
                <td data-l={isOpen ? "Price now" : "Sell price"} className="num-r">₹{num(isOpen ? p?.bid : t.exit_price)}</td>
                <td data-l="Profit / loss" className="num-r"><Pnl v={isOpen ? p?.unrealized : t.realized_pnl} /></td>
                <td data-l="Result">{isOpen ? <Pill tone="good" dot live>Open</Pill> : plain(EXIT, t.exit_reason)}</td>
                <td data-l="Held" className="num-r nowrap">{mins(t.entry_ts, t.exit_ts)}</td>
              </tr>;
            })}</tbody>
          </table>
        </div>)}
      <div className="muted" style={{ fontSize: 12, marginTop: 8 }}>Click any trade to see every step, the orders and the charges.</div>
      {open && <TradeDetail id={open} close={() => setOpen(null)} />}
    </section>
  );
}
