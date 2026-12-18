import { useEffect, useState } from "react";
import { api, send } from "./api";
import { BAD, GOOD, MUTED, btn, input, istDT, table, td, th } from "./ui";
import { type ThemeChoice, setThemeChoice, themeChoice } from "./theme";

type User = { id: string; email: string; role: string; is_active: boolean; created_at: string; last_login_at: string | null };
type Audit = { id: number; ts: string; email: string | null; action: string; detail: Record<string, unknown> };
const ROLES = ["admin", "operator", "viewer"];

/** Audit detail as key/value chips; nested values stay compact JSON. */
function Detail({ d }: { d: Record<string, unknown> }) {
  const entries = Object.entries(d ?? {});
  if (!entries.length) return <span style={{ color: MUTED }}>—</span>;
  return <div style={{ display: "flex", flexWrap: "wrap", gap: "4px 6px" }}>
    {entries.map(([k, v]) => {
      const text = typeof v === "string" ? v : JSON.stringify(v);
      return <span key={k} title={text} style={{ fontSize: 11.5, fontFamily: "var(--mono)", background: "var(--surface-2)",
        border: "1px solid var(--border)", borderRadius: 5, padding: "1px 6px", maxWidth: 520, overflow: "hidden",
        textOverflow: "ellipsis", whiteSpace: "nowrap" }}><span style={{ color: MUTED }}>{k}</span> {text}</span>;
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
      <table style={table}><thead><tr>{["Email", "Role", "Status", "Last sign-in", "Added", ""].map(h => <th key={h} style={th}>{h}</th>)}</tr></thead>
        <tbody>{users.map(u => <tr key={u.id}>
          <td style={td}>{u.email}{u.id === meId && <span style={{ opacity: 0.6 }}> (you)</span>}</td>
          <td style={td}><select style={btn} value={u.role} disabled={u.id === meId}
            onChange={e => act(send(`/api/users/${u.id}`, "PATCH", { role: e.target.value }), `${u.email} is now ${e.target.value}; signed out everywhere`)}>
            {ROLES.map(r => <option key={r}>{r}</option>)}</select></td>
          <td style={{ ...td, color: u.is_active ? GOOD : MUTED }}>{u.is_active ? "active" : "disabled"}</td>
          <td style={td}>{istDT(u.last_login_at)}</td><td style={td}>{istDT(u.created_at)}</td>
          <td style={{ ...td, display: "flex", gap: 6 }}>{u.id !== meId && <>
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
  "": "All activity", "login,login_failed,logout_all,password_changed": "Logins & sessions",
  "config_change": "Configuration changes", "kill_switch_on,kill_switch_off": "Kill switch",
  "user_created,user_updated,password_reset,sessions_revoked": "User management", "alert_prefs_changed": "Alert settings",
};

export function AuditPage() {
  const [rows, setRows] = useState<Audit[]>([]);
  const [action, setAction] = useState("");
  useEffect(() => { api<Audit[]>(`/api/audit?limit=300${action ? `&action=${action}` : ""}`).then(setRows).catch(() => {}); }, [action]);
  return <div className="card">
    <div style={{ display: "flex", justifyContent: "space-between", marginBottom: 8 }}><b>Who did what</b>
      <select style={btn} value={action} onChange={e => setAction(e.target.value)}>
        {Object.entries(GROUPS).map(([k, v]) => <option key={k} value={k}>{v}</option>)}</select></div>
    <table style={table}><thead><tr>{["Time", "User", "Action", "Detail"].map(h => <th key={h} style={th}>{h}</th>)}</tr></thead>
      <tbody>{rows.map(a => <tr key={a.id}><td style={{ ...td, whiteSpace: "nowrap", color: "var(--text-2)" }}>{istDT(a.ts)}</td>
        <td style={{ ...td, whiteSpace: "nowrap" }}>{a.email ?? "system"}</td>
        <td style={{ ...td, whiteSpace: "nowrap", fontWeight: 600, color: a.action === "login_failed" ? BAD : undefined }}>
          {a.action.replace(/_/g, " ")}</td>
        <td style={td}><Detail d={a.detail} /></td></tr>)}</tbody></table>
  </div>;
}

export function AccountPage({ email, onToken }: { email: string; onToken: (t: string | null) => void }) {
  const [cur, setCur] = useState(""), [pw, setPw] = useState(""), [pw2, setPw2] = useState("");
  const [msg, setMsg] = useState<[string, string] | null>(null);
  return <><Appearance /><div className="card">
    <b>My account</b> · {email}
    {msg && <div style={{ color: msg[0], margin: "6px 0" }}>{msg[1]}</div>}
    <form style={{ display: "flex", gap: 8, flexWrap: "wrap", margin: "12px 0" }} onSubmit={e => {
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
    <button style={btn} onClick={() => confirm("Sign out on every device, including this one?") &&
      send("/api/auth/logout-all", "POST").then(() => onToken(null))}>Sign out everywhere</button>
  </div></>;
}

const THEMES: [ThemeChoice, string, string][] = [
  ["dark", "Dark", "Trading-terminal dark"], ["light", "Light", "Bright, for daylight and print"],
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
