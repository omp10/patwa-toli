import { useEffect, useState } from "react";
import { api, API, send } from "./api";
import { BAD, Details, GOOD, MUTED, WARN, btn, input, td, th } from "./ui";

type Meta = { key: string; title: string; period: "date" | "week_of" | "month" | "range" | "none"; filters: string[] };
type Table = { title: string; columns: string[]; rows: (string | number | boolean | null)[][]; note: string | null };
type Report = { key: string; title: string; period: string; generated_at: string; filters: Record<string, string>;
  summary: { label: string; value: unknown }[]; tables: Table[]; notes: string[] };

const today = () => new Date().toLocaleDateString("en-CA", { timeZone: "Asia/Kolkata" });
const daysAgo = (n: number) => new Date(Date.now() - n * 864e5).toLocaleDateString("en-CA", { timeZone: "Asia/Kolkata" });
const fmt = (v: unknown) => v == null || v === "" ? "—" : typeof v === "number" ? v.toLocaleString("en-IN", { maximumFractionDigits: 2 })
  : typeof v === "boolean" ? (v ? "yes" : "no") : String(v);
const PNL_COLS = new Set(["Net", "Net P&L", "Gross", "Unrealized", "Net P&L (closed)"]);

function DataTable({ t }: { t: Table }) {
  const [all, setAll] = useState(false);
  const rows = all ? t.rows : t.rows.slice(0, 100);
  return (
    <div style={{ marginTop: 14 }}>
      <b style={{ fontSize: 14 }}>{t.title}</b>{t.note && <span style={{ fontSize: 12, color: MUTED }}> · {t.note}</span>}
      <span style={{ fontSize: 12, color: MUTED }}> · {t.rows.length} row{t.rows.length === 1 ? "" : "s"}</span>
      {t.rows.length === 0 ? <div style={{ fontSize: 12, color: MUTED, marginTop: 4 }}>No data for this period.</div> : (
        <div style={{ overflowX: "auto", marginTop: 4 }}>
          <table style={{ width: "100%", fontSize: 12, borderCollapse: "collapse" }}>
            <thead><tr>{t.columns.map(c => <th key={c} style={th}>{c}</th>)}</tr></thead>
            <tbody>{rows.map((r, i) => <tr key={i}>{r.map((v, j) => {
              const pnl = PNL_COLS.has(t.columns[j]) && typeof v === "number";
              return <td key={j} style={{ ...td, whiteSpace: "nowrap", color: pnl ? (v as number) > 0 ? GOOD : (v as number) < 0 ? BAD : undefined : undefined }}>{fmt(v)}</td>;
            })}</tr>)}</tbody>
          </table>
          {t.rows.length > 100 && <button style={{ ...btn, marginTop: 6 }} onClick={() => setAll(!all)}>
            {all ? "Show first 100" : `Show all ${t.rows.length}`}</button>}
        </div>
      )}
    </div>
  );
}

async function download(path: string) {
  const res = await fetch(`${API}${path}`, { headers: { Authorization: `Bearer ${localStorage.getItem("token") ?? ""}` } });
  if (!res.ok) throw new Error((await res.text()) || `${res.status}`);
  const name = /filename="([^"]+)"/.exec(res.headers.get("Content-Disposition") ?? "")?.[1] ?? "report";
  const url = URL.createObjectURL(await res.blob());
  const a = Object.assign(document.createElement("a"), { href: url, download: name });
  a.click();
  setTimeout(() => URL.revokeObjectURL(url), 2000);
}

export function ReportsPage() {
  const [metas, setMetas] = useState<Meta[]>([]);
  const [key, setKey] = useState("daily");
  const [p, setP] = useState<Record<string, string>>({ date: today(), from: daysAgo(30), to: today() });
  const [rep, setRep] = useState<Report | null>(null);
  const [busy, setBusy] = useState("");
  const [err, setErr] = useState("");
  const [runs, setRuns] = useState<{ id: string; name: string; status: string }[]>([]);
  useEffect(() => {
    api<Meta[]>("/api/reports").then(setMetas).catch(e => setErr(String(e.message ?? e)));
    api<{ id: string; name: string; status: string }[]>("/api/backtests").then(r => setRuns(r.filter(x => x.status === "done"))).catch(() => {});
  }, []);
  const meta = metas.find(m => m.key === key);
  const query = () => {
    if (!meta) return "";
    const q = new URLSearchParams();
    const keys = meta.period === "range" ? ["from", "to"] : meta.period === "none" ? [] : [meta.period];
    for (const k of [...keys, ...meta.filters]) if (p[k]) q.set(k, p[k]);
    return q.toString();
  };
  const view = () => {
    setBusy("view"); setErr("");
    api<Report>(`/api/reports/${key}?${query()}`).then(setRep).catch(e => setErr(e.message)).finally(() => setBusy(""));
  };
  const exp = (f: string) => {
    setBusy(f); setErr("");
    download(`/api/reports/${key}/export?format=${f}&${query()}`).catch(e => setErr(e.message)).finally(() => setBusy(""));
  };
  useEffect(() => { setRep(null); }, [key]);
  const set = (k: string) => (e: { target: { value: string } }) => setP({ ...p, [k]: e.target.value });
  const field = (k: string) => {
    switch (k) {
      case "date": return <label key={k}>Day <input type="date" style={input} value={p.date ?? ""} onChange={set(k)} /></label>;
      case "week_of": return <label key={k}>Week of <input type="date" style={input} value={p.week_of ?? today()} onChange={set(k)} /></label>;
      case "month": return <label key={k}>Month <input type="month" style={input} value={p.month ?? today().slice(0, 7)} onChange={set(k)} /></label>;
      case "direction": return <label key={k}>Direction <select style={input} value={p.direction ?? ""} onChange={set(k)}>
        <option value="">all</option><option>CALL</option><option>PUT</option></select></label>;
      case "timeframe": return <label key={k}>Timeframe <select style={input} value={p.timeframe ?? ""} onChange={set(k)}>
        <option value="">all</option>{["1m", "3m", "5m", "10m", "15m", "30m", "1h", "4h"].map(t => <option key={t}>{t}</option>)}</select></label>;
      case "strategy_version": return <label key={k}>Strategy version <input style={{ ...input, width: 80 }} value={p.strategy_version ?? ""} onChange={set(k)} placeholder="all" /></label>;
      case "run_id": return <label key={k}>Backtest <select style={input} value={p.run_id ?? ""} onChange={set(k)}>
        <option value="">latest finished</option>{runs.map(r => <option key={r.id} value={r.id}>{r.name}</option>)}</select></label>;
      default: return null;
    }
  };
  return <>
    <section className="card">
      <div className="section-head"><h2>Pick a report</h2></div>
      <div style={{ display: "flex", gap: 14, flexWrap: "wrap", alignItems: "center", fontSize: 13 }}>
        <label>Report <select value={key} onChange={e => setKey(e.target.value)} style={{ minWidth: 240 }}>
          {metas.map(m => <option key={m.key} value={m.key}>{m.title.replace(" Report", "")}</option>)}</select></label>
        {meta?.period === "range" && <>
          <label>From <input type="date" style={input} value={p.from} onChange={set("from")} /></label>
          <label>To <input type="date" style={input} value={p.to} onChange={set("to")} /></label></>}
        {meta && meta.period !== "range" && meta.period !== "none" && field(meta.period)}
        {meta?.filters.map(field)}
      </div>
      <div style={{ display: "flex", gap: 8, flexWrap: "wrap", alignItems: "center", marginTop: 14 }}>
        <button className="btn-primary" disabled={!!busy || !meta} onClick={view}>{busy === "view" ? "Loading…" : "Show report"}</button>
        <span style={{ color: MUTED, fontSize: 13, marginLeft: 6 }}>or download as</span>
        {(["pdf", "xlsx", "csv"] as const).map(f => <button key={f} disabled={!!busy || !meta} onClick={() => exp(f)}>
          {busy === f ? "…" : { pdf: "PDF", xlsx: "Excel", csv: "CSV" }[f]}</button>)}
      </div>
      {err && <div style={{ color: BAD, marginTop: 8, fontSize: 13 }}>{err}</div>}
    </section>
    {rep && <div className="card">
      <div style={{ display: "flex", justifyContent: "space-between", flexWrap: "wrap" }}>
        <b style={{ fontSize: 16 }}>{rep.title}</b>
        <span style={{ fontSize: 12, color: MUTED }}>{rep.period} · generated {new Date(rep.generated_at).toLocaleString("en-IN", { timeZone: "Asia/Kolkata" })}</span>
      </div>
      <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fill, minmax(170px, 1fr))", gap: 10, marginTop: 12 }}>
        {rep.summary.map(s => <div key={s.label} style={{ background: "var(--bg-inset)", borderRadius: 6, padding: "8px 10px" }}>
          <div style={{ fontSize: 11, color: MUTED }}>{s.label}</div>
          <div style={{ fontSize: 16, fontWeight: 600, color: /P&L|Worst day/.test(s.label) && typeof s.value === "number"
            ? s.value > 0 ? GOOD : s.value < 0 ? BAD : undefined : undefined }}>{fmt(s.value)}</div>
        </div>)}
      </div>
      {rep.notes.map(n => <div key={n} style={{ fontSize: 12, color: WARN, marginTop: 8 }}>{n}</div>)}
      {rep.tables.map(t => <DataTable key={t.title} t={t} />)}
    </div>}
    <ReplayPanel />
  </>;
}

type Diff = { field: string; original: unknown; replayed: unknown };
type Replay = { decision_id: string; ts: string; mode: string; config_version: string; what_if: boolean;
  reproduced: boolean | null; differences: Diff[]; original: Record<string, unknown>; replayed: Record<string, unknown> };

export const REPLAY_KEY = "replay_decision";

function ReplayPanel() {
  const [id, setId] = useState(() => sessionStorage.getItem(REPLAY_KEY) ?? "");
  const [cv, setCv] = useState("");
  const [versions, setVersions] = useState<{ id: number; version: string; ts: string }[]>([]);
  const [res, setRes] = useState<Replay | null>(null);
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState(false);
  const run = (decision = id) => {
    if (!decision.trim()) return;
    setBusy(true); setErr(""); setRes(null);
    send<Replay>(`/api/decision/${decision.trim()}/replay`, "POST", { config_version_id: cv ? Number(cv) : null })
      .then(setRes).catch(e => setErr(e.message)).finally(() => setBusy(false));
  };
  useEffect(() => {
    api<{ id: number; version: string; ts: string }[]>("/api/config/versions").then(setVersions).catch(() => {});
    const pending = sessionStorage.getItem(REPLAY_KEY);
    if (pending) { sessionStorage.removeItem(REPLAY_KEY); run(pending); }
  }, []);
  return (
    <section className="card" id="replay">
      <Details title="Replay a past signal" hint="advanced: re-run a signal from its saved data" open={!!id}>
      <div style={{ fontSize: 12.5, color: MUTED, margin: "0 0 10px" }}>
        Runs a past signal again from the market data saved at that moment. With the same settings it should give the
        same answer. Pick other settings to see what they would have decided. Tip: use the Replay button under
        Dashboard → Recent signals.
      </div>
      <div style={{ display: "flex", gap: 10, flexWrap: "wrap", fontSize: 13, alignItems: "center" }}>
        <input style={{ ...input, width: 320 }} placeholder="signal id" value={id} onChange={e => setId(e.target.value)} />
        <select style={input} value={cv} onChange={e => setCv(e.target.value)}>
          <option value="">same settings as then</option>
          {versions.map(v => <option key={v.id} value={v.id}>v{v.version} (#{v.id}, {new Date(v.ts).toLocaleDateString("en-IN")})</option>)}
        </select>
        <button style={{ ...btn, background: "var(--accent-soft)" }} disabled={busy} onClick={() => run()}>{busy ? "Replaying…" : "Replay"}</button>
      </div>
      {err && <div style={{ color: BAD, marginTop: 8, fontSize: 13 }}>{err}</div>}
      {res && <div style={{ marginTop: 12, fontSize: 13 }}>
        <div style={{ fontWeight: 600, color: res.what_if ? WARN : res.reproduced ? GOOD : BAD }}>
          {res.what_if ? `What-if with config v${res.config_version}: ${res.differences.length} difference(s)`
            : res.reproduced ? "✓ Reproduced exactly" : `✗ Not reproduced: ${res.differences.length} difference(s)`}
        </div>
        <div style={{ fontSize: 12, color: MUTED }}>
          Mode: {res.mode === "full" ? "full replay from stored inputs" : "decision only (this decision predates stored inputs)"}
        </div>
        <table style={{ fontSize: 12, borderCollapse: "collapse", marginTop: 8 }}>
          <thead><tr><th style={th}>Field</th><th style={th}>Original</th><th style={th}>Replayed</th></tr></thead>
          <tbody>
            {(res.differences.length ? res.differences : ["condition", "classification", "bullish_score", "bearish_score", "entry_permitted"]
              .map(f => ({ field: f, original: res.original[f], replayed: res.replayed[f] }))).map(d =>
              <tr key={d.field}><td style={td}>{d.field}</td><td style={td}>{fmt(d.original)}</td>
                <td style={{ ...td, color: res.differences.length ? WARN : undefined }}>{fmt(d.replayed)}</td></tr>)}
          </tbody>
        </table>
      </div>}
      </Details>
    </section>
  );
}
