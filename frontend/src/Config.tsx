import { useEffect, useRef, useState } from "react";
import { API, api, send } from "./api";
import { RuleBuilder, type RulesCfg } from "./Rules";
import { BAD, Banner, Details, GOOD, MUTED, WARN, input, istDT, table, td, th } from "./ui";

type Cfg = Record<string, unknown>;
type Change = { path: string; old: unknown; new: unknown };
type Version = { id: number; ts: string; version: string; source: string; note: string | null; user: string | null; changes: Change[] };
const show = (v: unknown) => v === undefined || v === null ? "—" : typeof v === "object" ? JSON.stringify(v) : String(v);
const TFS = ["1m", "3m", "5m", "10m", "15m", "30m", "1h", "4h"];
// settings with a fixed set of values get a dropdown instead of a free-text box
const CHOICES: Record<string, string[]> = {
  "risk.stop_mode": ["premium_pct", "atr"], "risk.target_mode": ["rr", "points"],
  "timeframes.active": TFS, "timeframes.higher": TFS, "greeks.source": ["local", "broker"],
  "risk.kill_switch_positions": ["close_all", "keep_managing"],
};
const HINTS: Record<string, string> = {
  "risk.stop_mode": "premium_pct: stop_loss_pct of premium · atr: |delta| × NIFTY ATR × atr_multiplier",
  "risk.atr_multiplier": "1 to 5",
  "risk.target_mode": "rr: target_rr × risk · points: |delta| × target_points NIFTY points",
  "risk.target_rr": "T1, T2 in R (2:1 = [1, 2])",
  "risk.target_points": "T1, T2 in NIFTY points",
  "risk.max_rr": "no target beyond this many R",
  "timeframes.compare": "any of " + TFS.join(", "),
};

function setIn(o: Cfg, path: string[], v: unknown): Cfg {
  const [k, ...rest] = path;
  return { ...o, [k]: rest.length ? setIn((o[k] as Cfg) ?? {}, rest, v) : v };
}

function Field({ path, value, base, edit, onChange }: { path: string[]; value: unknown; base: unknown; edit: boolean;
  onChange: (p: string[], v: unknown) => void }) {
  const [text, setText] = useState(JSON.stringify(value));
  const [bad, setBad] = useState(false);
  useEffect(() => { setText(JSON.stringify(value)); setBad(false); }, [value]);
  const changed = JSON.stringify(value) !== JSON.stringify(base);
  const key = path.join(".");
  let control;
  if (CHOICES[key] && typeof value === "string") control = <select disabled={!edit} style={{ ...input, width: 220 }} value={value}
    onChange={e => onChange(path, e.target.value)}>{CHOICES[key].map(o => <option key={o}>{o}</option>)}</select>;
  else if (typeof value === "boolean") control = <input type="checkbox" disabled={!edit} checked={value} onChange={e => onChange(path, e.target.checked)} />;
  else if (typeof value === "number") control = <input type="number" step="any" disabled={!edit} style={{ ...input, width: 120 }}
    value={value} onChange={e => e.target.value !== "" && onChange(path, Number(e.target.value))} />;
  else if (typeof value === "string") control = <input disabled={!edit} style={{ ...input, width: 220 }} value={value}
    onChange={e => onChange(path, e.target.value)} />;
  else control = <input disabled={!edit} style={{ ...input, width: 320, borderColor: bad ? BAD : undefined }} value={text}
    onChange={e => { setText(e.target.value); try { onChange(path, JSON.parse(e.target.value)); setBad(false); } catch { setBad(true); } }} />;
  return <tr><td style={{ ...td, fontFamily: "monospace", fontSize: 12 }}>{path.slice(1).join(".")}</td>
    <td style={td}>{control}{HINTS[key] && <span style={{ color: MUTED, fontSize: 11, marginLeft: 8 }}>{HINTS[key]}</span>}{changed && <span style={{ color: WARN, fontSize: 11, marginLeft: 8 }}>was {show(base)}</span>}</td></tr>;
}

function leaves(o: unknown, path: string[]): [string[], unknown][] {
  if (o && typeof o === "object" && !Array.isArray(o))
    return Object.entries(o as Cfg).flatMap(([k, v]) => leaves(v, [...path, k]));
  return [[path, o]];
}
const get = (o: unknown, p: string[]) => p.reduce<unknown>((a, k) => (a as Cfg | undefined)?.[k], o);

/** SOW 18: configuration with user, time and previous/new values on every change. */
export function ConfigPage({ isAdmin }: { isAdmin: boolean }) {
  const [base, setBase] = useState<Cfg | null>(null);
  const [draft, setDraft] = useState<Cfg | null>(null);
  const [versions, setVersions] = useState<Version[]>([]);
  const [preview, setPreview] = useState<Change[] | null>(null);
  const [note, setNote] = useState("");
  const [msg, setMsg] = useState<[string, string] | null>(null);
  const [openSec, setOpenSec] = useState<string>("risk");
  const fileRef = useRef<HTMLInputElement>(null);
  const load = () => {
    api<Cfg>("/api/config/strategy").then(c => { setBase(c); setDraft(c); setPreview(null); }).catch(e => setMsg([BAD, String(e)]));
    api<Version[]>("/api/config/versions").then(setVersions).catch(() => {});
  };
  useEffect(load, []);
  if (!draft || !base) return <div className="card">Loading configuration…</div>;
  const dirty = JSON.stringify(draft) !== JSON.stringify(base);
  const done = (r: { version: string; restart_required: string[] }) => {
    setMsg([GOOD, `Saved as ${r.version}. Analysis and trading picked it up immediately.` +
      (r.restart_required.length ? ` Restart needed for: ${r.restart_required.join(", ")}.` : "")]);
    setNote(""); load();
  };
  const save = () => send<{ version: string; restart_required: string[] }>("/api/config/strategy", "PUT", { config: draft, note })
    .then(done).catch(e => setMsg([BAD, String(e)]));
  const rollback = (v: Version) => confirm(`Restore the configuration of version ${v.version}? This creates a new version.`) &&
    send<{ version: string; restart_required: string[] }>(`/api/config/versions/${v.id}/rollback`, "POST").then(done)
      .catch(e => setMsg([BAD, String(e)]));
  const sections = Object.keys(draft).filter(k => typeof draft[k] === "object" && !k.startsWith("_") && k !== "rules");
  const download = async () => {
    const res = await fetch(`${API}/api/config/strategy/export`, { headers: { Authorization: `Bearer ${localStorage.getItem("token") ?? ""}` } });
    if (!res.ok) throw new Error((await res.text()) || `${res.status}`);
    const name = /filename="([^"]+)"/.exec(res.headers.get("Content-Disposition") ?? "")?.[1] ?? "patwa-strategy.yaml";
    const url = URL.createObjectURL(await res.blob());
    Object.assign(document.createElement("a"), { href: url, download: name }).click();
    setTimeout(() => URL.revokeObjectURL(url), 2000);
  };
  // the file is checked by the server and loaded into the editor as a draft; saving still needs Review + a note
  const upload = async (f: File) => {
    if (f.size > 256 * 1024) { setMsg([BAD, `${f.name} is larger than 256 KB`]); return; }
    const r = await send<{ config: Cfg; changes: Change[]; warnings: string[] }>("/api/config/strategy/parse", "POST",
      { text: await f.text(), filename: f.name });
    setDraft({ ...r.config, _version_id: base._version_id });
    setPreview(r.changes);
    setNote(`Uploaded ${f.name}`);
    setMsg(r.changes.length
      ? [r.warnings.length ? WARN : GOOD, `${f.name} is valid: ${r.changes.length} change(s) loaded below. Nothing is saved until you click Save new version.` +
        (r.warnings.length ? ` ${r.warnings.join("; ")}.` : "")]
      : [WARN, `${f.name} matches the active configuration: nothing to change.` + (r.warnings.length ? ` ${r.warnings.join("; ")}.` : "")]);
  };
  const edit = (path: string[], val: unknown) => { setDraft(d => setIn(d!, path, val)); setPreview(null); };
  const review = () => send<{ changes: Change[] }>("/api/config/strategy/preview", "POST", { config: draft, note: "preview" })
    .then(r => { setPreview(r.changes); setMsg(null); window.scrollTo({ top: 0, behavior: "smooth" }); })
    .catch(e => { setMsg([BAD, String(e)]); window.scrollTo({ top: 0, behavior: "smooth" }); });
  const label = (p: string) => COMMON.find(c => c[0] === p)?.[1] ?? ruleLabel(p) ?? p;
  return <>
    {msg && <Banner tone={msg[0] === BAD ? "bad" : msg[0] === WARN ? "warn" : "good"}>{msg[1]}</Banner>}
    {preview && <section className="card" style={{ borderLeft: `4px solid ${WARN}` }}>
      <div className="section-head"><h2>Check your {preview.length} change{preview.length === 1 ? "" : "s"}</h2></div>
      <table style={table}><thead><tr><th style={th}>Setting</th><th style={th}>Now</th><th style={th}>New</th></tr></thead>
        <tbody>{preview.map(c => <tr key={c.path}><td style={td}>{label(c.path)}</td>
          <td style={td}>{show(c.old)}</td><td style={td}>{show(c.new)}</td></tr>)}</tbody></table>
      <div style={{ display: "flex", flexWrap: "wrap", gap: 8, marginTop: 10 }}>
        <input style={{ flex: "1 1 220px" }} placeholder="Why are you changing this? (required)" value={note} onChange={e => setNote(e.target.value)} />
        <button className="btn-primary" disabled={note.trim().length < 3 || !preview.length} onClick={save}>Save</button>
        <button className="btn-ghost" onClick={() => setPreview(null)}>Back</button>
      </div>
    </section>}

    <section className="card cfg-head">
      <div className="section-head">
        <h2>Main settings</h2>
        <span className="muted" style={{ fontSize: 12.5 }}>Version {String(base.version)}{!isAdmin && " · read-only, only admins can change"}</span>
        {isAdmin && <div className="right">
          <button disabled={!dirty} className="btn-ghost" onClick={() => { setDraft(base); setPreview(null); }}>Undo changes</button>
          <button className="btn-primary" disabled={!dirty} onClick={review}>Review and save</button>
        </div>}
      </div>
      {COMMON_GROUPS.map(g => <div key={g} style={{ marginBottom: 14 }}>
        <div className="muted" style={{ fontSize: 11.5, fontWeight: 600, letterSpacing: ".06em", textTransform: "uppercase", marginBottom: 6 }}>{g}</div>
        <table className="cfg-table" style={table}><tbody>{COMMON.filter(c => c[3] === g).map(([p, l, help]) => {
          const path = p.split(".");
          const v = get(draft, path);
          if (v === undefined) return null;
          const changed = JSON.stringify(v) !== JSON.stringify(get(base, path));
          return <tr key={p}>
            <td style={{ ...td, width: "38%" }}><b style={{ fontWeight: 500 }}>{l}</b><div className="muted" style={{ fontSize: 12 }}>{help}</div></td>
            <td style={td}><Control path={path} value={v} edit={isAdmin} onChange={edit} />
              {changed && <span style={{ color: WARN, fontSize: 11.5, marginLeft: 8 }}>was {show(get(base, path))}</span>}</td>
          </tr>;
        })}</tbody></table>
      </div>)}
    </section>

    <RuleBuilder value={(draft.rules as RulesCfg | undefined) ?? { mode: "off", rules: [] }} base={base.rules as RulesCfg | undefined}
      edit={isAdmin} draft={draft} onChange={v => edit(["rules"], v)} onReview={review} />

    <section className="card">
      <Details title="All settings" hint="every value the engine uses, grouped as in the config file">
        {sections.map(sec => <div key={sec} style={{ borderTop: "1px solid var(--border)", padding: "8px 0" }}>
          <div className="clickable" onClick={() => setOpenSec(openSec === sec ? "" : sec)} style={{ display: "flex", justifyContent: "space-between", fontSize: 13.5 }}>
            <b>{SECTION[sec] ?? sec}</b><span className="muted">
              {leaves(draft[sec], [sec]).filter(([p, v]) => JSON.stringify(v) !== JSON.stringify(get(base, p))).length || ""} {openSec === sec ? "▾" : "▸"}</span></div>
          {openSec === sec && <table className="cfg-table" style={table}><tbody>{leaves(draft[sec], [sec]).map(([p, v]) =>
            <Field key={p.join(".")} path={p} value={v} base={get(base, p)} edit={isAdmin} onChange={edit} />)}</tbody></table>}
        </div>)}
      </Details>
      <Details title="Import or export a settings file" hint="YAML or JSON">
        <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
          <button title="The active settings as a YAML file" onClick={() => download().catch(e => setMsg([BAD, String(e)]))}>Download settings file</button>
          {isAdmin && <><button onClick={() => fileRef.current?.click()}
            title="Upload a whole settings file, or one holding only the settings to change">Upload settings file</button>
            <input ref={fileRef} type="file" accept=".yaml,.yml,.json,application/json,text/yaml" style={{ display: "none" }}
              onChange={e => { const f = e.target.files?.[0]; e.target.value = ""; if (f) upload(f).catch(err => setMsg([BAD, `${f.name}: ${err.message ?? err}`])); }} /></>}
        </div>
      </Details>
      <Details title="Change history" hint={`${versions.length} saved versions · restore any of them`}>
        <table style={table}><thead><tr>{["When", "Version", "By", "Why", "What changed", ""].map(h => <th key={h} style={th}>{h}</th>)}</tr></thead>
          <tbody>{versions.map((v, i) => <tr key={v.id}>
            <td style={td}>{istDT(v.ts)}</td><td style={td}>{v.version}{i === 0 && <span style={{ color: GOOD }}> (in use)</span>}</td>
            <td style={td}>{v.user ?? "system"}</td><td style={td}>{v.note ?? "—"}</td>
            <td style={{ ...td, fontSize: 12 }}>{v.changes.length === 0 ? "—" : v.changes.slice(0, 6).map(c =>
              <div key={c.path}>{label(c.path)}: {show(c.old)} → {show(c.new)}</div>)}
              {v.changes.length > 6 && <div className="muted">+{v.changes.length - 6} more</div>}</td>
            <td style={td}>{isAdmin && i > 0 && <button onClick={() => rollback(v)}>Restore</button>}</td></tr>)}</tbody></table>
      </Details>
    </section>
  </>;
}

/** "rules.rules.0.conditions.1.value" -> "Rule 1 › condition 2 › value" */
function ruleLabel(p: string): string | undefined {
  if (p === "rules.mode") return "How rules are used";
  if (p === "rules.rules") return "Trading rules";
  const m = /^rules\.rules\.(\d+)(?:\.conditions\.(\d+))?\.(\w+)$/.exec(p);
  if (!m) return undefined;
  return `Rule ${+m[1] + 1}${m[2] !== undefined ? ` › condition ${+m[2] + 1}` : ""} › ${m[3]}`;
}

/** The settings people actually change, in plain words. Everything else stays under "All settings". */
const COMMON: [string, string, string, string][] = [
  ["risk.capital", "Paper capital (₹)", "Virtual money the account starts with", "Money and risk"],
  ["risk.risk_per_trade_pct", "Risk per trade (%)", "Most you can lose on one trade, as % of capital", "Money and risk"],
  ["risk.daily_loss_limit_pct", "Daily loss limit (%)", "Trading stops for the day after this loss", "Money and risk"],
  ["risk.max_positions", "Max open trades", "How many trades can be open at once", "Money and risk"],
  ["risk.consecutive_loss_cooldown", "Pause after losses in a row", "Number of losing trades before a pause", "Money and risk"],
  ["risk.cooldown_minutes", "Pause length (minutes)", "How long the pause lasts", "Money and risk"],
  ["risk.stop_loss_pct", "Stop-loss (% of option price)", "Exit if the option falls this much", "Exits"],
  ["risk.target_rr", "Targets (× risk)", "Sell part at target 1, the rest at target 2. 2 means twice the amount risked", "Exits"],
  ["risk.max_holding_minutes", "Max time in a trade (minutes)", "Exit after this long", "Exits"],
  ["risk.square_off_time", "Close everything at", "End-of-day exit time (IST)", "Exits"],
  ["risk.entry_window", "Trading hours", "New trades only between these times (IST)", "Exits"],
  ["thresholds.qualified", "Score needed to trade", "Up or down score must reach this (0–100)", "Signals"],
  ["thresholds.a_plus", "Score for an A+ setup", "Best-quality band", "Signals"],
  ["thresholds.min_score_difference", "Minimum gap between scores", "Up and down scores must differ by this much", "Signals"],
  ["timeframes.active", "Candle size used for trading", "The main timeframe", "Signals"],
];
/** Two-value settings get two labelled boxes instead of a [a, b] list. */
const PAIR: Record<string, [string, string]> = { "risk.target_rr": ["Target 1", "Target 2"], "risk.entry_window": ["From", "To"] };
export const settingName = (path: string) => COMMON.find(c => c[0] === path)?.[1] ?? path;
const COMMON_GROUPS = ["Money and risk", "Exits", "Signals"];
const SECTION: Record<string, string> = {
  weights: "Points per check (weights)", thresholds: "Score thresholds", timeframes: "Timeframes", decision: "Decision rules",
  indicators: "Chart indicators", greeks: "Greeks", contract: "Option selection", analysis: "Analysis details",
  risk: "Risk and exits", execution: "Paper-fill simulation and charges", backtest: "Backtest",
};

function Control({ path, value, edit, onChange }: { path: string[]; value: unknown; edit: boolean; onChange: (p: string[], v: unknown) => void }) {
  const key = path.join(".");
  const [text, setText] = useState(JSON.stringify(value));
  useEffect(() => setText(JSON.stringify(value)), [value]);
  if (CHOICES[key] && typeof value === "string") return <select disabled={!edit} value={value}
    onChange={e => onChange(path, e.target.value)}>{CHOICES[key].map(o => <option key={o}>{o}</option>)}</select>;
  if (typeof value === "number") return <input type="number" step="any" disabled={!edit} style={{ width: 140 }}
    value={value} onChange={e => e.target.value !== "" && onChange(path, Number(e.target.value))} />;
  if (typeof value === "string") return <input type={key === "risk.square_off_time" ? "time" : "text"} disabled={!edit} style={{ width: 140 }}
    value={value} onChange={e => e.target.value !== "" && onChange(path, e.target.value)} />;
  if (PAIR[key] && Array.isArray(value) && value.length === 2) {
    const isTime = typeof value[0] === "string";
    return <span style={{ display: "inline-flex", gap: 8, alignItems: "center", flexWrap: "wrap" }}>{PAIR[key].map((l, i) =>
      <label key={l} className="pair"><span className="muted">{l}</span>
        <input type={isTime ? "time" : "number"} step={isTime ? undefined : "any"} disabled={!edit} value={value[i]}
          onChange={e => e.target.value !== "" && onChange(path, value.map((v, j) => j === i ? (isTime ? e.target.value : Number(e.target.value)) : v))} /></label>)}</span>;
  }
  return <input disabled={!edit} style={{ width: 180 }} value={text}
    onChange={e => { setText(e.target.value); try { onChange(path, JSON.parse(e.target.value)); } catch { /* keep typing */ } }} />;
}
