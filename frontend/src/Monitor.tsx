import { useEffect, useState } from "react";
import { api } from "./api";
import { BROKER, Banner, Card, Details, Kpi, Kpis, MUTED, Pill, istDT, num, plain, table, td, th } from "./ui";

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
  const late = age != null && age > 15 && !!d.market_open;
  const slow = d.stages.filter(s => s.p95 != null && s.p95 > s.warn_ms);
  const decision = d.stages.find(s => s.stage === "order") ?? d.stages[d.stages.length - 1];
  return <>
    {!d.worker_running ? <Banner tone="bad"><b>Market data is not running.</b> Start the market-data service; until then there are no prices, signals or trades.</Banner>
      : !c?.connected ? <Banner tone="bad"><b>Not connected to {d.broker ? plain(BROKER, d.broker) : "the broker"}.</b> {c?.last_error ?? "It will keep trying to reconnect."}</Banner>
      : late ? <Banner tone="warn"><b>Prices are late:</b> the last one arrived {num(age, 0)} seconds ago.</Banner>
      : slow.length ? <Banner tone="warn"><b>Connected, but some steps are slow:</b> {slow.map(s => s.label).join(", ")}.</Banner>
      : <Banner tone="good"><b>All good.</b> Connected to {plain(BROKER, d.broker)}, {d.market_open ? "prices are arriving on time" : "market is closed"}.</Banner>}
    <Card title="Broker connection" right={link}>
      <Kpis>
        <Kpi label="Broker" sub={d.market_open == null ? undefined : d.market_open ? "market open" : "market closed"}>{plain(BROKER, d.broker)}</Kpi>
        <Kpi label="Last price received" tone={late ? "bad" : undefined} sub={istDT(d.last_tick_at)}>{age == null ? "—" : `${num(age, 1)} s ago`}</Kpi>
        <Kpi label="Time to place a trade" sub="usual time after a candle closes">{fmt(decision?.p50)}</Kpi>
        <Kpi label="Connection drops" sub={`${c?.reconnects ?? 0} reconnects since start`}>{c?.disconnects ?? "—"}</Kpi>
      </Kpis>
      <Details title="Connection history">
        <div style={{ fontSize: 13, color: MUTED }}>
          Connected since {istDT(c?.last_connected_at)}
          {c?.last_disconnected_at && <> · last drop {istDT(c.last_disconnected_at)}{c.last_error && <> ({c.last_error})</>}</>}
          {" "}· service last checked in {istDT(d.heartbeat_at)}
        </div>
      </Details>
      <Details title="Delay at each step" hint="tick → candle → signal → paper order">
      <table style={table}>
        <thead><tr>{["Step", "What is measured", "Typical", "95% within", "Worst", "Latest", "Samples", ""].map(h =>
          <th key={h} style={{ ...th, textAlign: h === "Step" || h === "What is measured" || h === "" ? "left" : "right" }}>{h}</th>)}</tr></thead>
        <tbody>{d.stages.map(s => {
          const isSlow = s.p95 != null && s.p95 > s.warn_ms;
          return <tr key={s.stage}>
            <td style={{ ...td, fontWeight: 600, textTransform: "capitalize" }}>{s.stage}</td>
            <td style={{ ...td, color: MUTED }}>{s.label}</td>
            {[s.p50, s.p95, s.max, s.last].map((v, i) =>
              <td key={i} style={{ ...td, textAlign: "right", fontFamily: "var(--mono)", whiteSpace: "nowrap" }}>{fmt(v)}</td>)}
            <td style={{ ...td, textAlign: "right", fontFamily: "var(--mono)" }}>{s.n}</td>
            <td style={td}>{s.n === 0 ? <span className="muted" style={{ fontSize: 12 }}>no data yet</span>
              : isSlow ? <Pill tone="bad">slow</Pill> : <Pill tone="good">ok</Pill>}</td>
          </tr>;
        })}</tbody>
      </table>
      <div style={{ fontSize: 12, color: MUTED, marginTop: 10 }}>
        Each step is timed from the market's own clock, so a row includes every step above it. "Slow" means 95% of
        samples are over the limit ({d.stages.map(s => `${s.stage} ${fmt(s.warn_ms)}`).join(", ")}).
        Candle and signal times include a 2 s wait for late prices.
      </div>
      </Details>
    </Card>
  </>;
}
