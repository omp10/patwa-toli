import { useEffect, useRef, useState } from "react";
import { createChart, type IChartApi, type UTCTimestamp } from "lightweight-charts";
import { api } from "./api";
import { useChartColors } from "./theme";
import { Banner, Details, Kpi, Kpis, Pnl, Stat, inr, num, table, td, th } from "./ui";

type Group = { trades: number; wins: number; net: number; win_rate: number | null };
type Perf = {
  summary: Record<string, number | null>;
  equity_curve: { ts: string; equity: number; drawdown: number }[];
  daily: { date: string; pnl: number }[];
  [k: `by_${string}`]: Record<string, Group>;
};
type Filters = Record<string, string[]>;
const IST = 19800;
const LABEL: Record<string, string> = { direction: "CALL/PUT", classification: "Setup", timeframe: "Timeframe",
  condition: "Market condition", strategy_version: "Strategy version", exit_reason: "Exit type", expiry: "Expiry type" };

/** One single-series chart (never two y-axes); hover shows the exact value. */
export function SeriesChart({ points, kind, label, height = 220 }: { points: { time: number; value: number; color?: string }[];
  kind: "line" | "area" | "bars"; label: string; height?: number }) {
  const HEX = useChartColors();   // canvas charts need concrete colours, not CSS variables
  const box = useRef<HTMLDivElement>(null);
  const [hover, setHover] = useState<string>("");
  useEffect(() => {
    if (!box.current || !points.length) return;
    const chart: IChartApi = createChart(box.current, { height, layout: { background: { color: HEX.surface }, textColor: HEX.text },
      grid: { vertLines: { visible: false }, horzLines: { color: HEX.grid } }, timeScale: { timeVisible: kind !== "bars" },
      rightPriceScale: { borderVisible: false }, handleScroll: false, handleScale: false });
    const data = points.map(p => ({ ...p, time: p.time as UTCTimestamp }));
    const s = kind === "bars" ? chart.addHistogramSeries({ priceLineVisible: false, lastValueVisible: false })
      : kind === "area" ? chart.addAreaSeries({ lineColor: HEX.bad, topColor: `${HEX.bad}00`, bottomColor: `${HEX.bad}55`, lineWidth: 2,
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
  }, [points, kind, height, HEX]);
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

/** Results: four headline numbers and the equity curve; the rest is folded. */
export function PerformancePage() {
  const HEX = useChartColors();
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
  const pick = (k: string) => <select key={k} value={f[k] ?? ""} onChange={e => set(k, e.target.value)}>
    <option value="">{LABEL[k]}: all</option>{(opts[k] ?? []).map(o => <option key={o} value={o}>{o}</option>)}</select>;
  const extra = Object.keys(LABEL).filter(k => k !== "direction" && k !== "classification");
  return <>
    <section className="card">
      <div className="section-head" style={{ marginBottom: 0 }}>
        <span className="muted" style={{ fontSize: 13 }}>From</span><input type="date" value={f.from ?? ""} onChange={e => set("from", e.target.value)} />
        <span className="muted" style={{ fontSize: 13 }}>to</span><input type="date" value={f.to ?? ""} onChange={e => set("to", e.target.value)} />
        {pick("direction")}{pick("classification")}
        {Object.values(f).some(Boolean) && <button className="btn-ghost" onClick={() => setF({})}>Clear filters</button>}
      </div>
      <Details title="More filters" hint="timeframe, market condition, exit type…">
        <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>{extra.map(pick)}</div>
      </Details>
    </section>
    {err && <Banner tone="bad">{err}</Banner>}
    <section className="card">
      <Kpis>
        <Kpi label="Total profit / loss" sub={s.return_pct == null ? undefined : `${s.return_pct}% of capital`}><Pnl v={s.net_pnl} /></Kpi>
        <Kpi label="Trades" sub={`${s.wins ?? 0} won · ${s.losses ?? 0} lost`}>{s.trades ?? 0}</Kpi>
        <Kpi label="Win rate" sub="share of trades that made money">{s.win_rate == null ? "—" : `${s.win_rate}%`}</Kpi>
        <Kpi label="Biggest fall" sub="largest drop from a high point">₹{inr(s.max_drawdown)}</Kpi>
      </Kpis>
      <Details title="All numbers" hint="average win and loss, profit factor, costs…">
        <div style={{ display: "flex", gap: 24, flexWrap: "wrap" }}>
          <Stat label="Signals" hint="Confirmed BUY CALL / BUY PUT decisions">{s.signals ?? "—"}</Stat>
          <Stat label="Average win"><Pnl v={s.avg_profit} /></Stat>
          <Stat label="Average loss"><Pnl v={s.avg_loss} /></Stat>
          <Stat label="Profit factor" hint="Total won ÷ total lost. Above 1 means profitable.">{num(s.profit_factor)}</Stat>
          <Stat label="Average per trade"><Pnl v={s.expectancy} /></Stat>
          <Stat label="Biggest fall %">{num(s.max_drawdown_pct)}%</Stat>
          <Stat label="Best / worst streak">{s.max_consecutive_wins ?? 0} wins / {s.max_consecutive_losses ?? 0} losses</Stat>
          <Stat label="Average time held">{s.avg_holding_minutes == null ? "—" : `${s.avg_holding_minutes} min`}</Stat>
          <Stat label="Charges paid">₹{inr(s.total_costs)}</Stat>
        </div>
      </Details>
    </section>
    <SeriesChart label="Account value over time (after charges)" kind="line" points={equity} />
    <section className="card">
      <Details title="Daily profit / loss" hint="one bar per day">
        <SeriesChart label="Daily net profit / loss" kind="bars" points={daily} height={180} />
      </Details>
      <Details title="Falls from the high point" hint="drawdown chart">
        <SeriesChart label="Drawdown" kind="area" points={dd} />
      </Details>
      {p && <Details title="Which trades work best" hint="by CALL/PUT, setup, exit type, hour…">
        <div style={{ display: "flex", gap: 16, flexWrap: "wrap" }}>
          <Breakdown title="CALL vs PUT" g={p.by_direction} />
          <Breakdown title="Setup" g={p.by_classification} />
          <Breakdown title="How it closed" g={p.by_exit_reason} />
          <Breakdown title="Market condition" g={p.by_condition} />
          <Breakdown title="Timeframe" g={p.by_timeframe} />
          <Breakdown title="Expiry type" g={p.by_expiry_type} />
          <Breakdown title="Entry hour (IST)" g={p.by_hour} />
          <Breakdown title="Strategy version" g={p.by_strategy_version} />
        </div>
      </Details>}
    </section>
  </>;
}
