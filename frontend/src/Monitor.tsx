import { useEffect, useState } from "react";
import { api } from "./api";
import { Card, MUTED, Pill, Stat, istDT, num, table, td, th } from "./ui";

type Stage = { stage: string; label: string; warn_ms: number; n: number; p50?: number; p95?: number; max?: number;
  last?: number; last_at?: string };
type Conn = { connected: boolean; connects: number; reconnects: number; disconnects: number;
  last_connected_at: string | null; last_disconnected_at: string | null; last_error: string | null };
type Latency = { broker: string | null; market_open: boolean | null; worker_running: boolean; connection: Conn | null;
  last_tick_at: string | null; last_tick_age_s: number | null; heartbeat_at: string | null; stages: Stage[] };

const fmt = (ms?: number) => ms == null ? "—" : ms < 1000 ? `${num(ms, 0)} ms` : `${num(ms / 1000, 2)} s`;

/** Client request: broker connection and delay tracking, tick -> candle -> decision -> paper order. */
export function MonitorPage() {
  const [d, setD] = useState<Latency | null>(null);
  const [err, setErr] = useState("");
  useEffect(() => {
    const load = () => api<Latency>("/api/system/latency").then(x => { setD(x); setErr(""); }).catch(e => setErr(String(e)));
    load();
    const id = setInterval(load, 5000);
    return () => clearInterval(id);
  }, []);
  if (err) return <div className="alert alert-bad">{err}</div>;
  if (!d) return <Card>Loading…</Card>;
  const c = d.connection;
  const link = !d.worker_running ? <Pill tone="bad" dot>Worker down</Pill>
    : c?.connected ? <Pill tone="good" dot live>Connected</Pill> : <Pill tone="bad" dot>Disconnected</Pill>;
  const age = d.last_tick_age_s;
  return <>
    <Card title="Broker connection" right={link}>
      <div style={{ display: "flex", flexWrap: "wrap", gap: 24 }}>
        <Stat label="Broker">{d.broker ?? "—"}</Stat>
        <Stat label="Session">{d.market_open == null ? "—" : d.market_open ? "Open" : "Closed"}</Stat>
        <Stat label="Last tick" hint={d.last_tick_at ?? ""}>
          <span style={{ color: age != null && age > 15 && d.market_open ? "var(--bad)" : undefined }}>
            {age == null ? "—" : `${num(age, 1)} s ago`}</span></Stat>
        <Stat label="Reconnects" hint="Stream reconnections since the market-data worker started">{c?.reconnects ?? "—"}</Stat>
        <Stat label="Drops">{c?.disconnects ?? "—"}</Stat>
      </div>
      <div style={{ fontSize: 12, color: MUTED, marginTop: 10 }}>
        Connected since {istDT(c?.last_connected_at)}
        {c?.last_disconnected_at && <> · last drop {istDT(c.last_disconnected_at)}{c.last_error && <> ({c.last_error})</>}</>}
        {" "}· worker heartbeat {istDT(d.heartbeat_at)}
      </div>
    </Card>
    <Card title="Pipeline delays" right={<span className="muted" style={{ fontSize: 12 }}>latest 500 samples per stage · refreshes every 5 s</span>}>
      <table style={table}>
        <thead><tr>{["Stage", "Measured", "Median", "p95", "Worst", "Latest", "Samples", ""].map(h =>
          <th key={h} style={{ ...th, textAlign: h === "Stage" || h === "Measured" || h === "" ? "left" : "right" }}>{h}</th>)}</tr></thead>
        <tbody>{d.stages.map(s => {
          const slow = s.p95 != null && s.p95 > s.warn_ms;
          return <tr key={s.stage}>
            <td style={{ ...td, fontWeight: 600, textTransform: "capitalize" }}>{s.stage}</td>
            <td style={{ ...td, color: MUTED }}>{s.label}</td>
            {[s.p50, s.p95, s.max, s.last].map((v, i) =>
              <td key={i} style={{ ...td, textAlign: "right", fontFamily: "var(--mono)", whiteSpace: "nowrap" }}>{fmt(v)}</td>)}
            <td style={{ ...td, textAlign: "right", fontFamily: "var(--mono)" }}>{s.n}</td>
            <td style={td}>{s.n === 0 ? <span className="muted" style={{ fontSize: 12 }}>no data yet</span>
              : slow ? <Pill tone="bad">slow</Pill> : <Pill tone="good">ok</Pill>}</td>
          </tr>;
        })}</tbody>
      </table>
      <div style={{ fontSize: 12, color: MUTED, marginTop: 10 }}>
        Each stage is timed from market time (the exchange tick, or the moment the candle closed), so a row includes
        every stage above it. "Slow" means the p95 is over the limit ({d.stages.map(s => `${s.stage} ${fmt(s.warn_ms)}`).join(", ")}).
        Candle and decision delays include the 2 s grace the candle builder waits for late ticks.
      </div>
    </Card>
  </>;
}
