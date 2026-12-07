import { useEffect, useState } from "react";
import { api, send } from "./api";
import { Breakdown, SeriesChart } from "./Performance";
import { BAD, GOOD, MUTED, Pnl, Stat, WARN, btn, inr, input, istDT, num, table, td, th } from "./ui";

type Brief = { trades: number; win_rate: number | null; net_pnl: number; gross_pnl: number; total_costs: number;
  profit_factor: number | null; expectancy: number | null; avg_r: number | null; max_drawdown: number;
  max_consecutive_losses: number; avg_holding_minutes: number | null };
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
  return <div className="card">
    <b>New backtest</b>
    <div style={{ display: "flex", gap: 8, flexWrap: "wrap", alignItems: "center", margin: "10px 0", fontSize: 13 }}>
      <input style={{ ...input, width: 180 }} value={f.name} onChange={e => setF({ ...f, name: e.target.value })} />
      <span style={{ opacity: 0.6 }}>from</span><input type="date" style={input} value={f.from} onChange={e => setF({ ...f, from: e.target.value })} />
      <span style={{ opacity: 0.6 }}>to</span><input type="date" style={input} value={f.to} onChange={e => setF({ ...f, to: e.target.value })} />
      <span style={{ opacity: 0.6, marginLeft: 8 }}>timeframes</span>
      {TFS.map(t => <label key={t}><input type="checkbox" checked={tfs.includes(t)}
        onChange={() => setTfs(x => x.includes(t) ? x.filter(y => y !== t) : [...x, t])} /> {t}</label>)}
      <select style={btn} value={ver} onChange={e => setVer(e.target.value)}>
        <option value="">Active strategy version</option>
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
    <div style={{ display: "flex", gap: 8, alignItems: "center", marginTop: 8 }}>
      <button style={{ ...btn, background: "var(--accent)" }} disabled={!tfs.length} onClick={submit}>Run backtest</button>
      {err && <span style={{ color: BAD }}>{err}</span>}
    </div>
    <details style={{ marginTop: 10, fontSize: 12 }}><summary style={{ cursor: "pointer", opacity: 0.8 }}>
      Data available ({cov.filter(c => Object.keys(c.chain_snapshots).length).length} sessions with option-chain history)</summary>
      <table style={table}><thead><tr><th style={th}>Date</th><th style={th}>NIFTY 1m rows (raw)</th><th style={th}>Chain snapshots</th></tr></thead>
        <tbody>{cov.slice(0, 40).map(c => <tr key={c.date}><td style={td}>{c.date}</td><td style={td}>{c.nifty_minutes}</td>
          <td style={td}>{Object.entries(c.chain_snapshots).map(([s, n]) => `${n} ${s}`).join(", ") || "none"}</td></tr>)}</tbody></table>
    </details>
  </div>;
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
  if (!res) return <div className="card">{r.status === "failed" ? <span style={{ color: BAD }}>{r.error}</span> : `Status: ${r.status}`}</div>;
  const t = res.timeframes[tf];
  const s = t?.summary ?? {};
  const v = res.validation.by_timeframe[tf];
  const seen = new Set<number>();
  const uniq = (iso: string) => { let x = Math.floor(Date.parse(iso) / 1000) + 19800; while (seen.has(x)) x++; seen.add(x); return x; };
  const equity = t ? t.equity_curve.map(e => ({ time: uniq(e.ts), value: e.equity })) : [];
  return <>
    {res.warnings.map(w => <div key={w} className="card" style={{ color: WARN, padding: 10 }}>⚠ {w}</div>)}
    <div className="card"><b>Timeframe comparison</b> <span style={{ fontSize: 12, opacity: 0.6 }}>
      ({r.params.from} → {r.params.to}, strategy {r.strategy_version}, data: {res.data_sources.join(", ") || "none"})</span>
      <Compare label="Timeframe" rows={(r.comparison ?? []).map(c => ({ ...c, label: `${c.timeframe} (${c.signals} signals)` }))} />
      {!!r.params.override_changes?.length && <div style={{ fontSize: 12, marginTop: 8, opacity: 0.85 }}>Overrides: {r.params.override_changes
        .map(c => `${c.path} ${JSON.stringify(c.old)} → ${JSON.stringify(c.new)}`).join(" · ")}</div>}
    </div>
    <nav style={{ display: "flex", gap: 4, marginBottom: 12 }}>{Object.keys(res.timeframes).map(x =>
      <button key={x} style={{ ...btn, background: x === tf ? "var(--accent)" : btn.background }} onClick={() => setTf(x)}>{x}</button>)}</nav>
    {t && <>
      <div className="card" style={{ display: "flex", gap: 24, flexWrap: "wrap" }}>
        <Stat label="Net P&L"><Pnl v={s.net_pnl} /></Stat><Stat label="Gross P&L"><Pnl v={s.gross_pnl} /></Stat>
        <Stat label="Charges">{inr(s.total_costs)}</Stat><Stat label="Trades">{s.trades}</Stat>
        <Stat label="Won / lost">{s.wins} / {s.losses}</Stat><Stat label="Win rate">{s.win_rate == null ? "—" : `${s.win_rate}%`}</Stat>
        <Stat label="Profit factor">{num(s.profit_factor)}</Stat><Stat label="Expectancy"><Pnl v={s.expectancy} /></Stat>
        <Stat label="Avg R" hint="Net P&L per trade in multiples of its initial risk">{num(s.avg_r)}</Stat>
        <Stat label="Max drawdown">{inr(s.max_drawdown)}</Stat><Stat label="Max losses in a row">{s.max_consecutive_losses}</Stat>
        <Stat label="Avg hold">{s.avg_holding_minutes == null ? "—" : `${s.avg_holding_minutes}m`}</Stat>
        <Stat label="Decisions evaluated">{t.decisions_evaluated}</Stat>
      </div>
      <SeriesChart label={`Equity, ${tf} (after costs)`} kind="line" points={equity} />
      <div style={{ display: "flex", gap: 16, flexWrap: "wrap" }}>
        <Breakdown title="Market condition (session)" g={t.by_market_condition} />
        <Breakdown title="Setup" g={t.by_classification} /><Breakdown title="Expiry" g={t.by_expiry_type} />
        <Breakdown title="CALL vs PUT" g={t.by_direction} /><Breakdown title="Exit type" g={t.by_exit_reason} />
        <div className="card" style={{ flex: 1, minWidth: 220 }}><b>Entries blocked by risk rules</b>
          {Object.keys(t.entries_blocked).length === 0 ? <div style={{ opacity: 0.6 }}>None</div> :
            Object.entries(t.entries_blocked).map(([k, n]) => <div key={k} style={{ fontSize: 13 }}>{k}: {n}</div>)}
          {Object.entries(t.orders_rejected).map(([k, n]) => <div key={k} style={{ fontSize: 13, color: WARN }}>rejected ({k}): {n}</div>)}</div>
      </div>
      {v && <div className="card"><b>Validation</b> <span style={{ fontSize: 12, opacity: 0.6 }}>
        in-sample {res.validation.in_sample.from ?? "—"} → {res.validation.in_sample.to ?? "—"} ·
        out-of-sample {res.validation.out_of_sample.from ?? "—"} → {res.validation.out_of_sample.to ?? "—"}</span>
        <Compare label="Period" rows={[{ label: "In-sample", ...v.in_sample }, { label: "Out-of-sample", ...v.out_of_sample },
          ...(res.live_comparison && tf === res.live_comparison.timeframe ? [{ label: "Live paper (same dates)", ...res.live_comparison.paper }] : [])]} />
        {v.walk_forward.length > 1 && <><div style={{ marginTop: 10, fontSize: 13 }}>Walk-forward windows</div>
          <Compare label="Window" rows={v.walk_forward.map(w => ({ ...w, label: `${w.from} → ${w.to}` }))} /></>}
      </div>}
      <div className="card" style={{ overflowX: "auto" }}><b>Trades ({tf})</b>
        <table style={table}><thead><tr>{["Entry", "Contract", "Dir", "Qty", "Entry ₹", "Exit", "Exit ₹", "Reason", "Setup",
          "Session", "Charges", "Net"].map(h => <th key={h} style={th}>{h}</th>)}</tr></thead>
          <tbody>{trades.map(x => <tr key={x.id}><td style={td}>{istDT(x.entry_ts)}</td><td style={td}>{x.symbol}</td>
            <td style={td}>{x.direction}</td><td style={td}>{x.qty}</td><td style={td}>{num(x.entry_price)}</td>
            <td style={td}>{istDT(x.exit_ts)}</td><td style={td}>{num(x.exit_price)}</td><td style={td}>{x.exit_reason}</td>
            <td style={td}>{x.classification}</td><td style={{ ...td, fontSize: 11 }}>{x.market_conditions.join(", ")}</td>
            <td style={td}>{num(x.charges, 0)}</td><td style={td}><Pnl v={x.realized_pnl} /></td></tr>)}</tbody></table></div>
    </>}
    <div className="card"><b>Sessions</b> <span style={{ fontSize: 12, opacity: 0.6 }}>coverage: {Object.entries(res.coverage)
      .map(([k, n]) => `${k.replace(/_/g, " ")} ${n}`).join(" · ")}</span>
      <div style={{ fontSize: 12, marginTop: 6 }}>{res.sessions.map(x => <div key={x.date}>{x.date}: {x.conditions.join(", ") || "—"}</div>)}</div></div>
  </>;
}

/** SOW 12: configure, run and compare backtests. */
export function BacktestPage({ canRun, isAdmin }: { canRun: boolean; isAdmin: boolean }) {
  const [runs, setRuns] = useState<Run[]>([]);
  const [open, setOpen] = useState<string | null>(null);
  const load = () => api<Run[]>("/api/backtests").then(setRuns).catch(() => {});
  useEffect(() => { load(); const i = setInterval(load, 3000); return () => clearInterval(i); }, []);
  return <>
    {canRun && <NewRun onCreated={load} />}
    <div className="card"><b>Runs</b>
      <table style={table}><thead><tr>{["Created", "Name", "Range", "Timeframes", "Strategy", "Status", "Primary result", ""]
        .map(h => <th key={h} style={th}>{h}</th>)}</tr></thead>
        <tbody>{runs.map(r => {
          const best = r.comparison?.find(c => c.timeframe === "10m") ?? r.comparison?.[0];
          return <tr key={r.id} style={{ cursor: "pointer", background: open === r.id ? "var(--surface-2)" : undefined }}
            onClick={() => setOpen(open === r.id ? null : r.id)}>
            <td style={td}>{istDT(r.created_at)}</td><td style={td}>{r.name}</td><td style={td}>{r.params.from} → {r.params.to}</td>
            <td style={td}>{r.params.timeframes.join(", ")}</td><td style={td}>{r.strategy_version}</td>
            <td style={{ ...td, color: STATUS[r.status] }}>{r.status}{r.status === "running" && ` ${r.progress}%`}</td>
            <td style={td}>{best ? <>{best.timeframe}: {best.trades} trades, <Pnl v={best.net_pnl} /></> : r.error ? <span style={{ color: BAD }}>{r.error.slice(0, 60)}</span> : "—"}</td>
            <td style={td} onClick={e => e.stopPropagation()}>
              {canRun && ["queued", "running"].includes(r.status) && <button style={btn} onClick={() => send(`/api/backtests/${r.id}/cancel`, "POST").then(load)}>Cancel</button>}
              {isAdmin && !["running", "cancelling"].includes(r.status) && <button style={btn} onClick={() =>
                confirm(`Delete backtest "${r.name}" and its trades?`) && send(`/api/backtests/${r.id}`, "DELETE").then(load)}>Delete</button>}
            </td></tr>;
        })}</tbody></table>
      {runs.length === 0 && <div style={{ opacity: 0.6 }}>No backtests yet</div>}
    </div>
    {open && <RunDetail key={open} id={open} />}
  </>;
}
