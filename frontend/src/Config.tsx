import { useEffect, useRef, useState } from "react";
import { API, api, send } from "./api";
import { BAD, GOOD, MUTED, WARN, btn, input, istDT, table, td, th } from "./ui";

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
  const sections = Object.keys(draft).filter(k => typeof draft[k] === "object" && !k.startsWith("_"));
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
  return <>
    <div className="card cfg-head" style={{ display: "flex", justifyContent: "space-between", alignItems: "center", flexWrap: "wrap", gap: 8 }}>
      <div><b>Strategy configuration</b> · active version <b>{String(base.version)}</b>
        <div style={{ fontSize: 12, opacity: 0.6 }}>{isAdmin ? "Edits create a new version; the change, your note and the old/new values are audited."
          : "Read-only: only administrators can change the configuration."}</div></div>
      <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
        <button style={btn} title="The active configuration as a YAML file" onClick={() => download().catch(e => setMsg([BAD, String(e)]))}>Download YAML</button>
        {isAdmin && <><button style={btn} onClick={() => fileRef.current?.click()}
          title="Upload a whole configuration file, or one holding only the settings to change">Upload file</button>
          <input ref={fileRef} type="file" accept=".yaml,.yml,.json,application/json,text/yaml" style={{ display: "none" }}
            onChange={e => { const f = e.target.files?.[0]; e.target.value = ""; if (f) upload(f).catch(err => setMsg([BAD, `${f.name}: ${err.message ?? err}`])); }} />
          <button style={btn} disabled={!dirty} onClick={() => { setDraft(base); setPreview(null); }}>Discard</button>
          <button style={btn} disabled={!dirty} onClick={() => send<{ changes: Change[] }>("/api/config/strategy/preview", "POST",
            { config: draft, note: "preview" }).then(r => setPreview(r.changes)).catch(e => setMsg([BAD, String(e)]))}>Review changes</button>
        </>}
      </div>
    </div>
    {msg && <div className="card" style={{ color: msg[0] }}>{msg[1]}</div>}
    {preview && <div className="card" style={{ borderLeft: `4px solid ${WARN}` }}>
      <b>{preview.length} change(s)</b>
      <table style={table}><thead><tr><th style={th}>Setting</th><th style={th}>Current</th><th style={th}>New</th></tr></thead>
        <tbody>{preview.map(c => <tr key={c.path}><td style={{ ...td, fontFamily: "monospace" }}>{c.path}</td>
          <td style={td}>{show(c.old)}</td><td style={td}>{show(c.new)}</td></tr>)}</tbody></table>
      <div style={{ display: "flex", flexWrap: "wrap", gap: 8, marginTop: 8 }}>
        <input style={{ ...input, flex: "1 1 220px" }} placeholder="Reason for this change (required)" value={note} onChange={e => setNote(e.target.value)} />
        <button style={{ ...btn, background: "var(--accent)" }} disabled={note.trim().length < 3 || !preview.length} onClick={save}>Save new version</button>
      </div>
    </div>}
    {sections.map(sec => <div key={sec} className="card">
      <div onClick={() => setOpenSec(openSec === sec ? "" : sec)} style={{ cursor: "pointer", display: "flex", justifyContent: "space-between" }}>
        <b>{sec}</b><span style={{ opacity: 0.6 }}>
          {leaves(draft[sec], [sec]).filter(([p, v]) => JSON.stringify(v) !== JSON.stringify(get(base, p))).length || ""} {openSec === sec ? "▾" : "▸"}</span></div>
      {openSec === sec && <table className="cfg-table" style={table}><tbody>{leaves(draft[sec], [sec]).map(([p, v]) =>
        <Field key={p.join(".")} path={p} value={v} base={get(base, p)} edit={isAdmin}
          onChange={(path, val) => { setDraft(d => setIn(d!, path, val)); setPreview(null); }} />)}</tbody></table>}
    </div>)}
    <div className="card">
      <b>Version history</b>
      <table style={table}><thead><tr>{["#", "When", "Version", "Source", "By", "Note", "Changes", ""].map(h => <th key={h} style={th}>{h}</th>)}</tr></thead>
        <tbody>{versions.map((v, i) => <tr key={v.id}>
          <td style={td}>{v.id}</td><td style={td}>{istDT(v.ts)}</td><td style={td}>{v.version}{i === 0 && <span style={{ color: GOOD }}> (active)</span>}</td>
          <td style={td}>{v.source}</td><td style={td}>{v.user ?? "system"}</td><td style={td}>{v.note ?? "—"}</td>
          <td style={{ ...td, fontSize: 12 }}>{v.changes.length === 0 ? "—" : v.changes.slice(0, 6).map(c =>
            <div key={c.path}><code>{c.path}</code>: {show(c.old)} → {show(c.new)}</div>)}
            {v.changes.length > 6 && <div style={{ opacity: 0.6 }}>+{v.changes.length - 6} more</div>}</td>
          <td style={td}>{isAdmin && i > 0 && <button style={btn} onClick={() => rollback(v)}>Restore</button>}</td></tr>)}</tbody></table>
    </div>
  </>;
}
