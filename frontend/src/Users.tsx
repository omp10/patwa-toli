import { useEffect, useState } from "react";
import { api, send } from "./api";
import { settingName } from "./Config";
import { plainText, BAD, Details, GOOD, MUTED, btn, input, istDT, plain, table, td, th } from "./ui";
import { type ThemeChoice, setThemeChoice, themeChoice } from "./theme";

type User = { id: string; email: string; role: string; is_active: boolean; created_at: string; last_login_at: string | null };
type Audit = { id: number; ts: string; email: string | null; action: string; detail: Record<string, unknown> };
const ROLES = ["admin", "operator", "viewer"];

/** Activity types in plain words. */
const ACTION: Record<string, string> = {
  login: "Signed in", login_failed: "Failed sign-in", logout_all: "Signed out everywhere", password_changed: "Changed password",
  config_change: "Changed settings", kill_switch_on: "Stopped trading", kill_switch_off: "Resumed trading",
  user_created: "Added a person", user_updated: "Changed a person's access", password_reset: "Reset a password",
  sessions_revoked: "Signed someone out", alert_prefs_changed: "Changed alert settings",
  notification_prefs_changed: "Changed Telegram/email settings", notification_test: "Sent a test message",
  backtest_started: "Started a backtest", backtest_deleted: "Deleted a backtest", report_exported: "Downloaded a report",
  daily_report_sent: "Daily report sent",
};
const KEY: Record<string, string> = { ip: "from", note: "why", changes: "changed", version_id: "version", agent: "using", auto: "automatic" };
type Diff = { path: string; old: unknown; new: unknown };
const val = (v: unknown): string => v == null ? "none" : typeof v === "string" ? v : typeof v === "boolean" ? (v ? "yes" : "no")
  : Array.isArray(v) ? v.map(x => x && typeof x === "object" && "path" in x
    ? `${settingName((x as Diff).path)}: ${val((x as Diff).old)} → ${val((x as Diff).new)}` : val(x)).join(", ")
  : typeof v === "object" ? Object.entries(v).map(([k, x]) => `${k.replace(/_/g, " ")}: ${val(x)}`).join(", ") : String(v);

/** Technical details nobody reads in the log: ids, engine switches. */
const HIDE = ["target", "run_id", "oos_pct", "wf_sessions", "allow_synthetic", "override_changes"];
/** "Mozilla/5.0 (Windows NT 10.0…) … Chrome/159…" -> "Chrome on Windows" */
function device(ua: string): string {
  const app = /Edg\//.test(ua) ? "Edge" : /OPR\//.test(ua) ? "Opera" : /Firefox\//.test(ua) ? "Firefox" : /Chrome\//.test(ua) ? "Chrome"
    : /Safari\//.test(ua) ? "Safari" : ua.split("/")[0];
  const os = /Android/.test(ua) ? "Android" : /iPhone|iPad/.test(ua) ? "iPhone or iPad" : /Windows/.test(ua) ? "Windows"
    : /Mac OS X/.test(ua) ? "Mac" : /Linux/.test(ua) ? "Linux" : "";
  return os ? `${app} on ${os}` : app;
}

/** What an activity changed, as readable "name value" text. */
function Detail({ d, who }: { d: Record<string, unknown>; who?: string | null }) {
  const entries = Object.entries(d ?? {}).filter(([k, v]) => !HIDE.includes(k) && !(k === "auto" && v === false) && !(k === "email" && v === who)
    && v != null && v !== "" && !(typeof v === "object" && !Object.keys(v).length));
  if (!entries.length) return <span style={{ color: MUTED }}>—</span>;
  return <div style={{ display: "flex", flexWrap: "wrap", gap: "2px 14px", fontSize: 13 }}>
    {entries.map(([k, v]) => {
      return <span key={k} style={{ overflowWrap: "anywhere" }}><span style={{ color: MUTED }}>{KEY[k] ?? k.replace(/_/g, " ")}</span>{" "}
        {k === "agent" ? device(String(v)) : k === "reason" ? plainText(String(v)) : val(v)}</span>;
    })}
  </div>;
}

export function UsersPage({ meId }: { meId: string }) {
  const [users, setUsers] = useState<User[]>([]);
  const [msg, setMsg] = useState<[string, string] | null>(null);
  const [nu, setNu] = useState({ email: "", password: "", role: "viewer" });
  const load = () => api<User[]>("/api/users").then(setUsers).catch(e => setMsg([BAD, String(e)]));
  useEffect(() => { load(); }, []);
  const act = (p: Promise<unknown>, ok: string) => p.then(() => { setMsg([GOOD, ok]); load(); }).catch(e => setMsg([BAD, String(e)]));
  return <>
    <div className="card">
      <div className="section-head"><h2>People who can sign in</h2></div>
      <div className="help">Admin: everything · Operator: can stop trading and close trades · Viewer: can only look.</div>
      {msg && <div style={{ color: msg[0], margin: "6px 0" }}>{msg[1]}</div>}
      <table className="stack" style={table}><thead><tr>{["Email", "Role", "Status", "Last sign-in", "Added", ""].map(h => <th key={h} style={th}>{h}</th>)}</tr></thead>
        <tbody>{users.map(u => <tr key={u.id}>
          <td className="stack-title" style={td}>{u.email}{u.id === meId && <span style={{ opacity: 0.6 }}> (you)</span>}</td>
          <td data-l="Role" style={td}><select style={btn} value={u.role} disabled={u.id === meId}
            onChange={e => act(send(`/api/users/${u.id}`, "PATCH", { role: e.target.value }), `${u.email} is now ${e.target.value}; signed out everywhere`)}>
            {ROLES.map(r => <option key={r}>{r}</option>)}</select></td>
          <td data-l="Status" style={{ ...td, color: u.is_active ? GOOD : MUTED }}>{u.is_active ? "active" : "disabled"}</td>
          <td data-l="Last sign-in" style={td}>{istDT(u.last_login_at)}</td><td data-l="Added" style={td}>{istDT(u.created_at)}</td>
          <td style={{ ...td, display: "flex", gap: 6, flexWrap: "wrap" }}>{u.id !== meId && <>
            <button style={btn} onClick={() => act(send(`/api/users/${u.id}`, "PATCH", { is_active: !u.is_active }),
              `${u.email} ${u.is_active ? "disabled" : "enabled"}`)}>{u.is_active ? "Disable" : "Enable"}</button>
            <button style={btn} onClick={() => { const pw = prompt(`New password for ${u.email} (min 10 chars, not only letters or digits)`);
              if (pw) act(send(`/api/users/${u.id}/reset-password`, "POST", { new_password: pw }), `Password reset for ${u.email}`); }}>Reset password</button>
            <button className="btn-ghost" onClick={() => act(send(`/api/users/${u.id}/revoke-sessions`, "POST"), `${u.email} signed out everywhere`)}>Sign out</button>
          </>}</td></tr>)}</tbody></table>
    </div>
    <form className="card" style={{ display: "flex", gap: 8, flexWrap: "wrap", alignItems: "center" }} onSubmit={e => {
      e.preventDefault();
      act(send("/api/users", "POST", nu), `Created ${nu.email}`).then(() => setNu({ email: "", password: "", role: "viewer" }));
    }}>
      <b>Add a person</b>
      <input style={input} placeholder="email" value={nu.email} onChange={e => setNu({ ...nu, email: e.target.value })} />
      <input style={input} type="password" placeholder="first password (10+ characters)" value={nu.password} onChange={e => setNu({ ...nu, password: e.target.value })} />
      <select style={btn} value={nu.role} onChange={e => setNu({ ...nu, role: e.target.value })}>{ROLES.map(r => <option key={r}>{r}</option>)}</select>
      <button className="btn-primary" disabled={!nu.email || !nu.password}>Add</button>
    </form>
  </>;
}

const GROUPS: Record<string, string> = {
  "": "All activity", "login,login_failed,logout_all,password_changed": "Sign-ins",
  "config_change": "Settings changes", "kill_switch_on,kill_switch_off": "Trading stopped / resumed",
  "user_created,user_updated,password_reset,sessions_revoked": "People", "alert_prefs_changed": "Alert settings",
};

export function AuditPage() {
  const [rows, setRows] = useState<Audit[]>([]);
  const [action, setAction] = useState("");
  useEffect(() => { api<Audit[]>(`/api/audit?limit=300${action ? `&action=${action}` : ""}`).then(setRows).catch(() => {}); }, [action]);
  return <div className="card">
    <div style={{ display: "flex", justifyContent: "space-between", marginBottom: 8 }}><b>Who did what</b>
      <select style={btn} value={action} onChange={e => setAction(e.target.value)}>
        {Object.entries(GROUPS).map(([k, v]) => <option key={k} value={k}>{v}</option>)}</select></div>
    <table className="stack" style={table}><thead><tr>{["When", "Who", "What", "Details"].map(h => <th key={h} style={th}>{h}</th>)}</tr></thead>
      <tbody>{rows.map(a => <tr key={a.id}><td style={{ ...td, whiteSpace: "nowrap", color: "var(--text-2)" }}>{istDT(a.ts)}</td>
        <td style={{ ...td, whiteSpace: "nowrap" }}>{a.email ?? (a.action === "login_failed" ? "unknown" : "system")}</td>
        <td style={{ ...td, whiteSpace: "nowrap", fontWeight: 600, color: a.action === "login_failed" ? BAD : undefined }}>
          {plain(ACTION, a.action)}</td>
        <td style={td}><Detail d={a.detail} who={a.email} /></td></tr>)}</tbody></table>
  </div>;
}

export function AccountPage({ email, onToken }: { email: string; onToken: (t: string | null) => void }) {
  const [cur, setCur] = useState(""), [pw, setPw] = useState(""), [pw2, setPw2] = useState("");
  const [msg, setMsg] = useState<[string, string] | null>(null);
  return <><Appearance /><div className="card">
    <div className="section-head"><h2>Sign-in and password</h2><span className="muted">{email}</span></div>
    {msg && <div style={{ color: msg[0], margin: "6px 0" }}>{msg[1]}</div>}
    <Details title="Change password">
    <form style={{ display: "flex", gap: 8, flexWrap: "wrap", margin: "4px 0" }} onSubmit={e => {
      e.preventDefault();
      if (pw !== pw2) return setMsg([BAD, "New passwords do not match"]);
      send<{ access_token: string }>("/api/auth/change-password", "POST", { current_password: cur, new_password: pw })
        .then(r => { onToken(r.access_token); setMsg([GOOD, "Password changed; other sessions were signed out"]); setCur(""); setPw(""); setPw2(""); })
        .catch(err => setMsg([BAD, String(err)]));
    }}>
      <input style={input} type="password" placeholder="current password" value={cur} onChange={e => setCur(e.target.value)} />
      <input style={input} type="password" placeholder="new password" value={pw} onChange={e => setPw(e.target.value)} />
      <input style={input} type="password" placeholder="repeat new password" value={pw2} onChange={e => setPw2(e.target.value)} />
      <button style={btn} disabled={!cur || !pw}>Change password</button>
    </form>
    </Details>
    <Details title="Lost a device?" hint="sign out everywhere, including here">
    <button style={btn} onClick={() => confirm("Sign out on every device, including this one?") &&
      send("/api/auth/logout-all", "POST").then(() => onToken(null))}>Sign out everywhere</button>
    </Details>
  </div></>;
}

const THEMES: [ThemeChoice, string, string][] = [
  ["dark", "Dark", "Black, easy at night"], ["light", "Light", "Bright, for daylight and print"],
  ["system", "System", "Follow this device's setting"],
];

/** Per-browser theme choice; applies instantly, no save needed. */
function Appearance() {
  const [choice, setChoice] = useState<ThemeChoice>(themeChoice);
  const pick = (c: ThemeChoice) => { setThemeChoice(c); setChoice(c); };
  return <div className="card">
    <b>Appearance</b>
    <div className="muted" style={{ fontSize: 12.5, marginTop: 2 }}>Saved in this browser; applies straight away.</div>
    <div className="segmented" role="radiogroup" aria-label="Theme">
      {THEMES.map(([id, label, hint]) => <button key={id} role="radio" aria-checked={choice === id} title={hint}
        className={choice === id ? "on" : ""} onClick={() => pick(id)}>
        <span className={`swatch swatch-${id}`} />{label}</button>)}
    </div>
  </div>;
}
