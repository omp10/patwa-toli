import { useEffect, useRef, useState } from "react";
import { createChart, type IChartApi, type UTCTimestamp } from "lightweight-charts";
import { api } from "./api";
import { BAD, Pnl, Stat, btn, inr, input, num, table, td, th } from "./ui";

type Group = { trades: number; wins: number; net: number; win_rate: number | null };
type Perf = {
  summary: Record<string, number | null>;
  equity_curve: { ts: string; equity: number; drawdown: number }[];
  daily: { date: string; pnl: number }[];
  [k: `by_${string}`]: Record<string, Group>;
};
type Filters = Record<string, string[]>;
const IST = 19800;
// lightweight-charts draws on canvas and cannot read CSS variables: hex copies of the theme tokens.
const HEX = { surface: "#11161f", grid: "#171d29", text: "#b4bdcb", accent: "#6ea4ff", good: "#2ec27e", bad: "#f0525f" };
const LABEL: Record<string, string> = { direction: "CALL/PUT", classification: "Setup", timeframe: "Timeframe",
  condition: "Market condition", strategy_version: "Strategy version", exit_reason: "Exit type", expiry: "Expiry type" };

/** One single-series chart (never two y-axes); hover shows the exact value. */
export function SeriesChart({ points, kind, label, height = 220 }: { points: { time: number; value: number; color?: string }[];
  kind: "line" | "area" | "bars"; label: string; height?: number }) {
  const box = useRef<HTMLDivElement>(null);
  const [hover, setHover] = useState<string>("");
  useEffect(() => {
    if (!box.current || !points.length) return;
    const chart: IChartApi = createChart(box.current, { height, layout: { background: { color: HEX.surface }, textColor: HEX.text },
      grid: { vertLines: { visible: false }, horzLines: { color: HEX.grid } }, timeScale: { timeVisible: kind !== "bars" },
      rightPriceScale: { borderVisible: false }, handleScroll: false, handleScale: false });
    const data = points.map(p => ({ ...p, time: p.time as UTCTimestamp }));
    const s = kind === "bars" ? chart.addHistogramSeries({ priceLineVisible: false, lastValueVisible: false })
      : kind === "area" ? chart.addAreaSeries({ lineColor: HEX.bad, topColor: "#f0525f00", bottomColor: "#f0525f55", lineWidth: 2,
        priceLineVisible: false })
      : chart.addLineSeries({ color: HEX.accent, lineWidth: 2, priceLineVisible: false });
    s.setData(data);
    chart.timeScale().fitContent();
    chart.subscribeCrosshairMove(e => {
      const v = e.seriesData.get(s) as { value?: number } | undefined;
      setHover(v?.value != null && e.time ? `${new Date(((e.time as number) - IST) * 1000).toLocaleString("en-IN",
        { timeZone: "Asia/Kolkata", day: "2-digit", month: "short", hour: kind === "bars" ? undefined : "2-digit",
          minute: kind === "bars" ? undefined : "2-digit" })}: ${inr(v.value)}` : "");
    });
    return () => chart.remove();
  }, [points, kind, height]);
  return <div className="card" style={{ flex: 1, minWidth: 340 }}>
    <div style={{ display: "flex", justifyContent: "space-between", fontSize: 13, marginBottom: 6 }}>
      <b>{label}</b><span style={{ opacity: 0.8 }}>{hover}</span></div>
    {points.length ? <div ref={box} /> : <div style={{ opacity: 0.6, height: 60 }}>No closed trades for these filters</div>}
  </div>;
}

export function Breakdown({ title, g }: { title: string; g: Record<string, Group> }) {
  const rows = Object.entries(g);
  if (!rows.length) return null;
  return <div className="card" style={{ flex: 1, minWidth: 260 }}>
    <b>{title}</b>
    <table style={table}><thead><tr><th style={th} /><th style={th}>Trades</th><th style={th}>Win %</th><th style={th}>Net</th></tr></thead>
      <tbody>{rows.map(([k, v]) => <tr key={k}><td style={td}>{k}</td><td style={td}>{v.trades}</td>
        <td style={td}>{num(v.win_rate, 1)}</td><td style={td}><Pnl v={v.net} /></td></tr>)}</tbody></table>
  </div>;
}

/** SOW 11.8 performance dashboard with the 11.9 filters. */
export function PerformancePage() {
  const [f, setF] = useState<Record<string, string>>({});
  const [opts, setOpts] = useState<Filters>({});
  const [p, setP] = useState<Perf | null>(null);
  const [err, setErr] = useState("");
  useEffect(() => { api<Filters>("/api/performance/filters").then(setOpts).catch(() => {}); }, []);
  useEffect(() => {
    const qs = new URLSearchParams(Object.entries(f).filter(([, v]) => v)).toString();
    api<Perf>(`/api/performance${qs ? `?${qs}` : ""}`).then(x => { setP(x); setErr(""); }).catch(e => setErr(String(e)));
  }, [f]);
  const set = (k: string, v: string) => setF(o => ({ ...o, [k]: v }));
  const s = p?.summary ?? {};
  const seen = new Set<number>();
  const uniq = (iso: string) => { let t = Math.floor(Date.parse(iso) / 1000) + IST; while (seen.has(t)) t++; seen.add(t); return t; };
  const equity = p ? p.equity_curve.map(e => ({ time: uniq(e.ts), value: e.equity })) : [];
  seen.clear();
  const dd = p ? p.equity_curve.map(e => ({ time: uniq(e.ts), value: e.drawdown })) : [];
  const daily = p ? p.daily.map(d => ({ time: Date.parse(`${d.date}T00:00:00Z`) / 1000, value: d.pnl, color: d.pnl >= 0 ? HEX.good : HEX.bad })) : [];
  return <>
    <div className="card" style={{ display: "flex", gap: 8, flexWrap: "wrap", alignItems: "center", fontSize: 13 }}>
      <span style={{ opacity: 0.6 }}>From</span><input type="date" style={input} value={f.from ?? ""} onChange={e => set("from", e.target.value)} />
      <span style={{ opacity: 0.6 }}>to</span><input type="date" style={input} value={f.to ?? ""} onChange={e => set("to", e.target.value)} />
      {Object.keys(LABEL).map(k => <select key={k} style={btn} value={f[k] ?? ""} onChange={e => set(k, e.target.value)}>
        <option value="">{LABEL[k]}: all</option>{(opts[k] ?? []).map(o => <option key={o} value={o}>{o}</option>)}</select>)}
      {Object.values(f).some(Boolean) && <button style={btn} onClick={() => setF({})}>Clear</button>}
    </div>
    {err && <div className="card" style={{ color: BAD }}>{err}</div>}
    <div className="card" style={{ display: "flex", gap: 24, flexWrap: "wrap" }}>
      <Stat label="Net P&L"><Pnl v={s.net_pnl} /></Stat>
      <Stat label="Signals" hint="Confirmed BUY CALL / BUY PUT decisions">{s.signals ?? "—"}</Stat>
      <Stat label="Paper trades">{s.trades ?? 0}</Stat>
      <Stat label="Won / lost">{s.wins ?? 0} / {s.losses ?? 0}</Stat>
      <Stat label="Win rate">{s.win_rate == null ? "—" : `${s.win_rate}%`}</Stat>
      <Stat label="Avg profit"><Pnl v={s.avg_profit} /></Stat>
      <Stat label="Avg loss"><Pnl v={s.avg_loss} /></Stat>
      <Stat label="Profit factor" hint="Gross wins / gross losses">{num(s.profit_factor)}</Stat>
      <Stat label="Expectancy" hint="Average net P&L per trade"><Pnl v={s.expectancy} /></Stat>
      <Stat label="Max drawdown">{inr(s.max_drawdown)} <span style={{ fontSize: 12, opacity: 0.6 }}>({num(s.max_drawdown_pct)}%)</span></Stat>
      <Stat label="Max wins / losses in a row">{s.max_consecutive_wins ?? 0} / {s.max_consecutive_losses ?? 0}</Stat>
      <Stat label="Avg holding">{s.avg_holding_minutes == null ? "—" : `${s.avg_holding_minutes} min`}</Stat>
      <Stat label="Transaction costs">{inr(s.total_costs)}</Stat>
      <Stat label="Return on capital">{s.return_pct == null ? "—" : `${s.return_pct}%`}</Stat>
    </div>
    <div style={{ display: "flex", gap: 16, flexWrap: "wrap" }}>
      <SeriesChart label="Equity (after costs)" kind="line" points={equity} />
      <SeriesChart label="Drawdown from peak" kind="area" points={dd} />
    </div>
    <SeriesChart label="Daily net P&L" kind="bars" points={daily} height={180} />
    {p && <div style={{ display: "flex", gap: 16, flexWrap: "wrap" }}>
      <Breakdown title="CALL vs PUT" g={p.by_direction} />
      <Breakdown title="Setup" g={p.by_classification} />
      <Breakdown title="Exit type" g={p.by_exit_reason} />
      <Breakdown title="Market condition" g={p.by_condition} />
      <Breakdown title="Timeframe" g={p.by_timeframe} />
      <Breakdown title="Expiry type" g={p.by_expiry_type} />
      <Breakdown title="Entry hour (IST)" g={p.by_hour} />
      <Breakdown title="Strategy version" g={p.by_strategy_version} />
    </div>}
    {p && p.daily.length > 0 && <div className="card"><b>Daily P&L (table)</b>
      <table style={table}><tbody>{p.daily.map(d => <tr key={d.date}><td style={td}>{d.date}</td><td style={td}><Pnl v={d.pnl} /></td></tr>)}</tbody></table></div>}
  </>;
}
