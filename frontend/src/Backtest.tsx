import { useEffect, useState } from "react";
import { api, send } from "./api";
import { Breakdown, SeriesChart } from "./Performance";
import { BAD, Banner, Details, EXIT, GOOD, Kpi, Kpis, MUTED, Pnl, RULE, SETUP, Stat, Tabs, WARN, inr, input, istDT, num, plain, table, td, th } from "./ui";

type Brief = { trades: number; win_rate: number | null; net_pnl: number; gross_pnl: number; total_costs: number;
  profit_factor: number | null; expectancy: number | null; avg_r: number | null; max_drawdown: number;
  max_consecutive_losses: number; avg_holding_minutes: number | null };
const failure = (e: string | null) => e?.startsWith("interrupted") ? "Stopped halfway because the system restarted. Run it again." : e ?? "";
type Run = { id: string; name: string; created_at: string; status: string; progress: number; error: string | null;
  params: { from: string; to: string; timeframes: string[]; override_changes?: { path: string; old: unknown; new: unknown }[] };
  strategy_version: string; comparison: ({ timeframe: string; signals: number } & Brief)[] | null; warnings: string[] | null };
type Group = { trades: number; wins: number; net: number; win_rate: number | null };
type TfResult = { summary: Record<string, number | null>; equity_curve: { ts: string; equity: number; drawdown: number }[];
  daily: { date: string; pnl: number }[]; decisions_evaluated: number; entries_blocked: Record<string, number>;
  orders_rejected: Record<string, number>; [k: `by_${string}`]: Record<string, Group> };
type Results = { timeframes: Record<string, TfResult>; coverage: Record<string, number>; data_sources: string[];
  primary_timeframe: string; sessions: { date: string; conditions: string[] }[]; warnings: string[];
  validation: { out_of_sample_pct: number; in_sample: { from: string | null; to: string | null };
    out_of_sample: { from: string | null; to: string | null };
    by_timeframe: Record<string, { in_sample: Brief; out_of_sample: Brief; walk_forward: ({ from: string; to: string } & Brief)[] }> };
  live_comparison?: { timeframe: string; backtest: Brief; paper: Brief } };
type Trade = { id: number; timeframe: string; symbol: string; direction: string; qty: number; entry_ts: string;
  entry_price: number; exit_ts: string; exit_price: number; exit_reason: string; charges: number; realized_pnl: number;
  classification: string | null; market_conditions: string[] };
type Coverage = { date: string; nifty_minutes: number; chain_snapshots: Record<string, number> };
type Version = { id: number; version: string; ts: string; source: string };

const TFS = ["1m", "3m", "5m", "10m", "15m", "30m", "1h", "4h"];
const STATUS: Record<string, string> = { done: GOOD, failed: BAD, running: WARN, queued: MUTED, cancelling: WARN, cancelled: MUTED };
// quick overrides (SOW 12.2); anything else goes in the JSON box
const QUICK: [string, string, number][] = [
  ["thresholds.a_plus", "A+ threshold", 85], ["thresholds.qualified", "Qualified threshold", 75],
  ["thresholds.min_score_difference", "Min score gap", 15], ["thresholds.min_contract_score", "Min contract score", 60],
  ["risk.risk_per_trade_pct", "Risk per trade %", 0.5], ["risk.stop_loss_pct", "Stop-loss % of premium", 25],
  ["risk.trailing_activation_rr", "Trail starts at R", 1], ["risk.max_holding_minutes", "Max holding (min)", 90],
  ["execution.slippage_ticks", "Slippage ticks", 1], ["execution.brokerage_per_order", "Brokerage / order", 20],
];

function setPath(o: Record<string, unknown>, path: string, v: unknown) {
  const ks = path.split(".");
  let cur = o;
  ks.slice(0, -1).forEach(k => { cur[k] = (cur[k] as Record<string, unknown>) ?? {}; cur = cur[k] as Record<string, unknown>; });
  cur[ks[ks.length - 1]] = v;
}

function Compare({ rows, label }: { rows: ({ label: string } & Brief)[]; label: string }) {
  return <table style={table}><thead><tr>{[label, "Trades", "Win %", "Net P&L", "Costs", "Profit factor", "Expectancy",
    "Avg R", "Max DD", "Max losses in a row", "Avg hold"].map(h => <th key={h} style={th}>{h}</th>)}</tr></thead>
    <tbody>{rows.map(r => <tr key={r.label}><td style={td}><b>{r.label}</b></td><td style={td}>{r.trades}</td>
      <td style={td}>{num(r.win_rate, 1)}</td><td style={td}><Pnl v={r.net_pnl} /></td><td style={td}>{inr(r.total_costs)}</td>
      <td style={td}>{num(r.profit_factor)}</td><td style={td}><Pnl v={r.expectancy} /></td><td style={td}>{num(r.avg_r)}</td>
      <td style={td}>{inr(r.max_drawdown)}</td><td style={td}>{r.max_consecutive_losses}</td>
      <td style={td}>{r.avg_holding_minutes == null ? "—" : `${r.avg_holding_minutes}m`}</td></tr>)}</tbody></table>;
}

function NewRun({ onCreated }: { onCreated: () => void }) {
  const today = new Date().toISOString().slice(0, 10);
  const [f, setF] = useState({ name: "Backtest", from: today, to: today, oos_pct: 30, wf_sessions: 5, allow_synthetic: true });
  const [tfs, setTfs] = useState(["3m", "5m", "10m"]);
  const [ver, setVer] = useState<string>("");
  const [versions, setVersions] = useState<Version[]>([]);
  const [quick, setQuick] = useState<Record<string, string>>({});
  const [json, setJson] = useState("");
  const [err, setErr] = useState("");
  const [cov, setCov] = useState<Coverage[]>([]);
  useEffect(() => {
    api<Version[]>("/api/config/versions").then(setVersions).catch(() => {});
    api<Coverage[]>("/api/backtests/coverage").then(c => {
      setCov(c);
      const withChain = c.filter(x => Object.keys(x.chain_snapshots).length).map(x => x.date).sort();
      if (withChain.length) setF(o => ({ ...o, from: withChain[0], to: withChain[withChain.length - 1] }));
    }).catch(() => {});
  }, []);
  const submit = () => {
    const overrides: Record<string, unknown> = {};
    try { if (json.trim()) Object.assign(overrides, JSON.parse(json)); } catch { return setErr("Advanced overrides are not valid JSON"); }
    Object.entries(quick).forEach(([k, v]) => v !== "" && setPath(overrides, k, Number(v)));
    send("/api/backtests", "POST", { ...f, timeframes: tfs, overrides,
      strategy_version_id: ver ? Number(ver) : null }).then(() => { setErr(""); onCreated(); }).catch(e => setErr(String(e)));
  };
  const days = cov.filter(c => Object.keys(c.chain_snapshots).length).length;
  const tfBox = (t: string) => <label key={t} style={{ fontSize: 13 }}><input type="checkbox" checked={tfs.includes(t)}
    onChange={() => setTfs(x => x.includes(t) ? x.filter(y => y !== t) : [...x, t])} /> {t}</label>;
  return <section className="card">
    <div className="section-head"><h2>Test the strategy on past days</h2>
      <span className="muted" style={{ fontSize: 12.5 }}>{days} day{days === 1 ? "" : "s"} of option data available</span></div>
    <div style={{ display: "flex", gap: 10, flexWrap: "wrap", alignItems: "center", fontSize: 13 }}>
      <label>Name <input style={{ width: 170 }} value={f.name} onChange={e => setF({ ...f, name: e.target.value })} /></label>
      <label>From <input type="date" value={f.from} onChange={e => setF({ ...f, from: e.target.value })} /></label>
      <label>To <input type="date" value={f.to} onChange={e => setF({ ...f, to: e.target.value })} /></label>
      <span className="muted">Candle size:</span>{["3m", "5m", "10m", "15m"].map(tfBox)}
      <button className="btn-primary" disabled={!tfs.length} onClick={submit}>Run test</button>
    </div>
    {err && <div style={{ marginTop: 10 }}><Banner tone="bad">{err}</Banner></div>}
    <Details title="Advanced settings" hint="change thresholds or risk just for this test, validation split…">
    <div style={{ display: "flex", gap: 10, flexWrap: "wrap", alignItems: "center", marginBottom: 10, fontSize: 13 }}>
      <span className="muted">Other candle sizes:</span>{TFS.filter(t => !["3m", "5m", "10m", "15m"].includes(t)).map(tfBox)}
      <select value={ver} onChange={e => setVer(e.target.value)}>
        <option value="">Current strategy settings</option>
        {versions.map(v => <option key={v.id} value={v.id}>#{v.id} {v.version} ({v.source})</option>)}</select>
    </div>
    <div style={{ display: "flex", gap: 12, flexWrap: "wrap", fontSize: 12 }}>
      {QUICK.map(([k, label, def]) => <label key={k} style={{ display: "flex", flexDirection: "column", gap: 2 }}>
        <span style={{ opacity: 0.6 }}>{label}</span>
        <input style={{ ...input, width: 110 }} type="number" step="any" placeholder={String(def)} value={quick[k] ?? ""}
          onChange={e => setQuick({ ...quick, [k]: e.target.value })} /></label>)}
      <label style={{ display: "flex", flexDirection: "column", gap: 2 }}><span style={{ opacity: 0.6 }}>Out-of-sample %</span>
        <input style={{ ...input, width: 90 }} type="number" value={f.oos_pct} onChange={e => setF({ ...f, oos_pct: Number(e.target.value) })} /></label>
      <label style={{ display: "flex", flexDirection: "column", gap: 2 }}><span style={{ opacity: 0.6 }}>Walk-forward window (sessions)</span>
        <input style={{ ...input, width: 90 }} type="number" value={f.wf_sessions} onChange={e => setF({ ...f, wf_sessions: Number(e.target.value) })} /></label>
      <label style={{ alignSelf: "flex-end" }}><input type="checkbox" checked={f.allow_synthetic}
        onChange={e => setF({ ...f, allow_synthetic: e.target.checked })} /> allow synthetic chains (mock)</label>
    </div>
    <textarea style={{ ...input, width: "100%", height: 54, marginTop: 10, fontFamily: "monospace", fontSize: 12 }}
      placeholder='Advanced overrides as JSON, e.g. {"weights": {"open_interest": 25, "eps": 15}, "contract": {"max_premium": 400}}'
      value={json} onChange={e => setJson(e.target.value)} />
    </Details>
    <Details title="Which days have data" hint={`${days} with option-chain history`}>
      <table style={table}><thead><tr><th style={th}>Date</th><th style={th}>NIFTY minutes</th><th style={th}>Option-chain snapshots</th></tr></thead>
        <tbody>{cov.slice(0, 40).map(c => <tr key={c.date}><td style={td}>{c.date}</td><td style={td}>{c.nifty_minutes}</td>
          <td style={td}>{Object.entries(c.chain_snapshots).map(([s, n]) => `${n} ${s}`).join(", ") || "none"}</td></tr>)}</tbody></table>
    </Details>
  </section>;
}

function RunDetail({ id }: { id: string }) {
  const [r, setR] = useState<(Run & { results: Results | null }) | null>(null);
  const [tf, setTf] = useState("");
  const [trades, setTrades] = useState<Trade[]>([]);
  useEffect(() => { api<Run & { results: Results | null }>(`/api/backtests/${id}`).then(x => {
    setR(x); setTf(x.results?.primary_timeframe ?? x.params.timeframes[0]); }).catch(() => {}); }, [id]);
  useEffect(() => { if (tf) api<Trade[]>(`/api/backtests/${id}/trades?timeframe=${tf}`).then(setTrades).catch(() => {}); }, [id, tf]);
  if (!r) return <div className="card">Loading…</div>;
  const res = r.results;
  if (!res) return <div className="card">{r.status === "failed" ? <span style={{ color: BAD }}>{failure(r.error)}</span> : `Status: ${r.status}`}</div>;
  const t = res.timeframes[tf];
  const s = t?.summary ?? {};
  const v = res.validation.by_timeframe[tf];
  const seen = new Set<number>();
  const uniq = (iso: string) => { let x = Math.floor(Date.parse(iso) / 1000) + 19800; while (seen.has(x)) x++; seen.add(x); return x; };
  const equity = t ? t.equity_curve.map(e => ({ time: uniq(e.ts), value: e.equity })) : [];
  return <>
    {res.warnings.map(w => <Banner key={w} tone="warn">{w}</Banner>)}
    <section className="card">
      <div className="section-head"><h2>Result: {r.name}</h2>
        <span className="muted" style={{ fontSize: 12.5 }}>{r.params.from} → {r.params.to}</span>
        <div className="right"><Tabs value={tf} onChange={setTf} options={Object.keys(res.timeframes).map(x => [x, `${x} candles`] as [string, string])} /></div>
      </div>
      {t && <Kpis>
        <Kpi label="Total profit / loss" sub={`after ₹${inr(s.total_costs)} charges`}><Pnl v={s.net_pnl} /></Kpi>
        <Kpi label="Trades" sub={`${s.wins ?? 0} won · ${s.losses ?? 0} lost`}>{s.trades ?? 0}</Kpi>
        <Kpi label="Win rate">{s.win_rate == null ? "—" : `${s.win_rate}%`}</Kpi>
        <Kpi label="Biggest fall">₹{inr(s.max_drawdown)}</Kpi>
      </Kpis>}
      <Details title="Compare candle sizes" hint="the same days tested on each timeframe">
        <Compare label="Timeframe" rows={(r.comparison ?? []).map(c => ({ ...c, label: `${c.timeframe} (${c.signals} signals)` }))} />
        <div className="muted" style={{ fontSize: 12, marginTop: 6 }}>Strategy {r.strategy_version} · data: {res.data_sources.join(", ") || "none"}</div>
        {!!r.params.override_changes?.length && <div style={{ fontSize: 12, marginTop: 4 }}>Changed for this test: {r.params.override_changes
          .map(c => `${c.path} ${JSON.stringify(c.old)} → ${JSON.stringify(c.new)}`).join(" · ")}</div>}
      </Details>
    </section>
    {t && <>
      <SeriesChart label={`Account value, ${tf} (after charges)`} kind="line" points={equity} />
      <section className="card">
      <Details title="All numbers" hint="profit factor, average R, streaks…">
      <div style={{ display: "flex", gap: 24, flexWrap: "wrap" }}>
        <Stat label="Before charges"><Pnl v={s.gross_pnl} /></Stat>
        <Stat label="Profit factor" hint="Total won ÷ total lost. Above 1 means profitable.">{num(s.profit_factor)}</Stat>
        <Stat label="Average per trade"><Pnl v={s.expectancy} /></Stat>
        <Stat label="Average R" hint="Profit per trade as a multiple of the money risked">{num(s.avg_r)}</Stat>
        <Stat label="Worst losing streak">{s.max_consecutive_losses}</Stat>
        <Stat label="Average time held">{s.avg_holding_minutes == null ? "—" : `${s.avg_holding_minutes} min`}</Stat>
        <Stat label="Signals checked">{t.decisions_evaluated}</Stat>
      </div>
      </Details>
      <Details title="Which trades work best" hint="by market condition, setup, CALL/PUT…">
      <div style={{ display: "flex", gap: 16, flexWrap: "wrap" }}>
        <Breakdown title="Market condition" g={t.by_market_condition} />
        <Breakdown title="Setup" g={t.by_classification} /><Breakdown title="Expiry" g={t.by_expiry_type} />
        <Breakdown title="CALL vs PUT" g={t.by_direction} /><Breakdown title="How it closed" g={t.by_exit_reason} />
        <div className="card" style={{ flex: 1, minWidth: 220 }}><b>Trades blocked by safety rules</b>
          {Object.keys(t.entries_blocked).length === 0 ? <div className="empty">None</div> :
            Object.entries(t.entries_blocked).map(([k, n]) => <div key={k} style={{ fontSize: 13 }}>{plain(RULE, k)}: {n}</div>)}
          {Object.entries(t.orders_rejected).map(([k, n]) => <div key={k} style={{ fontSize: 13, color: WARN }}>rejected ({k}): {n}</div>)}</div>
      </div>
      </Details>
      {v && <Details title="Does it hold up on unseen days?" hint="in-sample vs out-of-sample and walk-forward">
        <div className="muted" style={{ fontSize: 12.5, marginBottom: 6 }}>
          Tuned on {res.validation.in_sample.from ?? "—"} → {res.validation.in_sample.to ?? "—"}, checked on{" "}
          {res.validation.out_of_sample.from ?? "—"} → {res.validation.out_of_sample.to ?? "—"}. Similar numbers on both = more trustworthy.</div>
        <Compare label="Period" rows={[{ label: "In-sample", ...v.in_sample }, { label: "Out-of-sample", ...v.out_of_sample },
          ...(res.live_comparison && tf === res.live_comparison.timeframe ? [{ label: "Live paper (same dates)", ...res.live_comparison.paper }] : [])]} />
        {v.walk_forward.length > 1 && <><div style={{ marginTop: 10, fontSize: 13 }}>Walk-forward windows</div>
          <Compare label="Window" rows={v.walk_forward.map(w => ({ ...w, label: `${w.from} → ${w.to}` }))} /></>}
      </Details>}
      <Details title="Every trade in this test" hint={`${trades.length} trades`}>
        <div style={{ overflowX: "auto" }}>
        <table style={table}><thead><tr>{["Bought", "Option", "Qty", "Buy price", "Sold", "Sell price", "Why it closed", "Setup",
          "Day type", "Net"].map(h => <th key={h} style={th}>{h}</th>)}</tr></thead>
          <tbody>{trades.map(x => <tr key={x.id}><td style={td}>{istDT(x.entry_ts)}</td><td style={td}>{x.symbol}</td>
            <td style={td}>{x.qty}</td><td style={td}>₹{num(x.entry_price)}</td>
            <td style={td}>{istDT(x.exit_ts)}</td><td style={td}>₹{num(x.exit_price)}</td><td style={td}>{plain(EXIT, x.exit_reason)}</td>
            <td style={td}>{plain(SETUP, x.classification)}</td><td style={{ ...td, fontSize: 11.5 }}>{x.market_conditions.join(", ")}</td>
            <td style={td}><Pnl v={x.realized_pnl} /></td></tr>)}</tbody></table></div>
      </Details>
      <Details title="Days tested" hint={Object.entries(res.coverage).map(([k, n]) => `${k.replace(/_/g, " ")} ${n}`).join(" · ")}>
        <div style={{ fontSize: 12.5 }}>{res.sessions.map(x => <div key={x.date}>{x.date}: {x.conditions.join(", ") || "—"}</div>)}</div>
      </Details>
      </section>
    </>}
  </>;
}

const STATUS_TEXT: Record<string, string> = { done: "Finished", failed: "Failed", running: "Running", queued: "Waiting",
  cancelling: "Stopping", cancelled: "Stopped" };

/** Backtest: run a test in one row; past tests below; click one to see its result. */
export function BacktestPage({ canRun, isAdmin }: { canRun: boolean; isAdmin: boolean }) {
  const [runs, setRuns] = useState<Run[]>([]);
  const [open, setOpen] = useState<string | null>(null);
  const load = () => api<Run[]>("/api/backtests").then(setRuns).catch(() => {});
  useEffect(() => { load(); const i = setInterval(load, 3000); return () => clearInterval(i); }, []);
  return <>
    {canRun && <NewRun onCreated={load} />}
    <section className="card">
      <div className="section-head"><h2>Past tests</h2><span className="muted" style={{ fontSize: 12.5 }}>Click one to see its result</span></div>
      {runs.length === 0 ? <div className="empty">No tests yet.</div> :
      <table className="stack" style={table}><thead><tr>{["When", "Name", "Days", "Status", "Result", ""]
        .map(h => <th key={h} style={th}>{h}</th>)}</tr></thead>
        <tbody>{runs.map(r => {
          const best = r.comparison?.find(c => c.timeframe === "10m") ?? r.comparison?.[0];
          return <tr key={r.id} className="clickable" style={{ background: open === r.id ? "var(--surface-2)" : undefined }}
            onClick={() => setOpen(open === r.id ? null : r.id)}>
            <td data-l="When" style={td}>{istDT(r.created_at)}</td><td className="stack-title" style={td}><b>{r.name}</b></td><td data-l="Days" style={td}>{r.params.from} → {r.params.to}</td>
            <td data-l="Status" style={{ ...td, color: STATUS[r.status] }}>{STATUS_TEXT[r.status] ?? r.status}{r.status === "running" && ` ${r.progress}%`}</td>
            <td data-l="Result" style={td}>{best ? <span>{best.trades} trades, <Pnl v={best.net_pnl} /> <span className="muted">({best.timeframe})</span></span>
              : r.error ? <span style={{ color: BAD }}>{failure(r.error).slice(0, 80)}</span> : "—"}</td>
            <td style={td} onClick={e => e.stopPropagation()}>
              {canRun && ["queued", "running"].includes(r.status) && <button onClick={() => send(`/api/backtests/${r.id}/cancel`, "POST").then(load)}>Stop</button>}
              {isAdmin && !["running", "cancelling"].includes(r.status) && <button className="btn-ghost" onClick={() =>
                confirm(`Delete test "${r.name}" and its trades?`) && send(`/api/backtests/${r.id}`, "DELETE").then(load)}>Delete</button>}
            </td></tr>;
        })}</tbody></table>}
    </section>
    {open && <RunDetail key={open} id={open} />}
  </>;
}
