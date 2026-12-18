import { useEffect, useState } from "react";
import { api, send } from "./api";
import { BAD, Details, GOOD, MUTED, btn, input, istDT, td, th } from "./ui";

type ChannelPrefs = { enabled: boolean; min_level: string; types: string[] | null };
type State = {
  prefs: { telegram: ChannelPrefs; email: ChannelPrefs; daily_report: { enabled: boolean; time: string; channels: string[] };
    watchdog: { enabled: boolean } };
  channels: Record<string, { configured: boolean; recipients: number }>;
  levels: string[]; types: { type: string; label: string; level: string }[];
};
type Delivery = { id: number; ts: string; kind: string; channel: string; recipient: string; status: string; attempts: number; error: string | null };

const NAMES: Record<string, string> = { telegram: "Telegram", email: "Email" };

export function NotificationsPanel({ isAdmin }: { isAdmin: boolean }) {
  const [s, setS] = useState<State | null>(null);
  const [log, setLog] = useState<Delivery[]>([]);
  const [msg, setMsg] = useState<{ ok: boolean; text: string } | null>(null);
  const load = () => {
    api<State>("/api/notifications").then(setS).catch(e => setMsg({ ok: false, text: e.message }));
    api<Delivery[]>("/api/notifications/deliveries?limit=30").then(setLog).catch(() => {});
  };
  useEffect(load, []);
  if (!s) return <div className="card">Notifications: loading…</div>;
  const save = (body: object) => send<State>("/api/notifications", "PUT", body).then(x => { setS(x); setMsg({ ok: true, text: "Saved" }); })
    .catch(e => setMsg({ ok: false, text: e.message }));
  const act = (p: Promise<Record<string, unknown>>, what: string) => p
    .then(r => { setMsg({ ok: true, text: `${what}: ${JSON.stringify(r)}` }); load(); })
    .catch(e => setMsg({ ok: false, text: e.message }));
  return (
    <section className="card">
      <Details title="Send alerts to Telegram or email" hint={!s.channels.telegram.configured && !s.channels.email.configured
        ? "not set up on the server"
        : [s.prefs.telegram.enabled && "Telegram on", s.prefs.email.enabled && "Email on"].filter(Boolean).join(" · ") || "both off"}>
      <div style={{ fontSize: 12.5, color: MUTED, margin: "0 0 10px" }}>
        The bot token, chat ids and email server are set in the server's .env file and never shown here.
        An alert is sent only if it is also ticked under "Which alerts to send".
      </div>
      <table style={{ fontSize: 13, borderCollapse: "collapse" }}>
        <thead><tr><th style={th}>Channel</th><th style={th}>Server setup</th><th style={th}>Send</th><th style={th}>Minimum level</th><th style={th} /></tr></thead>
        <tbody>{(["telegram", "email"] as const).map(ch => {
          const p = s.prefs[ch], c = s.channels[ch];
          return <tr key={ch}>
            <td style={td}>{NAMES[ch]}</td>
            <td style={{ ...td, color: c.configured ? GOOD : MUTED }}>{c.configured ? `configured, ${c.recipients} recipient(s)` : "not configured"}</td>
            <td style={td}><label><input type="checkbox" disabled={!isAdmin} checked={p.enabled}
              onChange={e => save({ [ch]: { enabled: e.target.checked } })} /> on</label></td>
            <td style={td}><select style={input} disabled={!isAdmin} value={p.min_level}
              onChange={e => save({ [ch]: { min_level: e.target.value } })}>{s.levels.map(l => <option key={l}>{l}</option>)}</select></td>
            <td style={td}>{isAdmin && <button style={btn} disabled={!c.configured}
              onClick={() => act(send("/api/notifications/test", "POST", { channel: ch }), "Test")}>Send test</button>}</td>
          </tr>;
        })}</tbody>
      </table>
      <div style={{ display: "flex", gap: 14, flexWrap: "wrap", alignItems: "center", marginTop: 12, fontSize: 13 }}>
        <label><input type="checkbox" disabled={!isAdmin} checked={s.prefs.daily_report.enabled}
          onChange={e => save({ daily_report: { enabled: e.target.checked } })} /> End-of-day report (PDF) at</label>
        <input type="time" style={input} disabled={!isAdmin} value={s.prefs.daily_report.time}
          onChange={e => e.target.value && save({ daily_report: { time: e.target.value } })} />
        <span style={{ color: MUTED }}>IST, weekdays, via</span>
        {(["email", "telegram"] as const).map(ch => <label key={ch}><input type="checkbox" disabled={!isAdmin}
          checked={s.prefs.daily_report.channels.includes(ch)} onChange={e => save({ daily_report: { channels:
            e.target.checked ? [...s.prefs.daily_report.channels, ch] : s.prefs.daily_report.channels.filter(x => x !== ch) } })} /> {NAMES[ch]}</label>)}
        {isAdmin && <button style={btn} onClick={() => act(send("/api/notifications/daily-report", "POST"), "Daily report")}>Send today's now</button>}
      </div>
      <div style={{ marginTop: 8, fontSize: 13 }}>
        <label><input type="checkbox" disabled={!isAdmin} checked={s.prefs.watchdog.enabled}
          onChange={e => save({ watchdog: { enabled: e.target.checked } })} /> Watchdog: alert when the database or a service stops, and when it recovers</label>
      </div>
      {msg && <div style={{ fontSize: 12, marginTop: 8, color: msg.ok ? GOOD : BAD }}>{msg.text}</div>}
      <div style={{ marginTop: 14 }}>
        <b style={{ fontSize: 13 }}>Recently sent</b>
        {log.length === 0 ? <div style={{ fontSize: 12, color: MUTED }}>None yet.</div> :
          <table style={{ width: "100%", fontSize: 12, borderCollapse: "collapse", marginTop: 4 }}>
            <thead><tr>{["Time", "Kind", "Channel", "To", "Status", "Tries", "Error"].map(h => <th key={h} style={th}>{h}</th>)}</tr></thead>
            <tbody>{log.map(d => <tr key={d.id}>
              <td style={td}>{istDT(d.ts)}</td><td style={td}>{d.kind}</td><td style={td}>{NAMES[d.channel] ?? d.channel}</td>
              <td style={td}>{d.recipient}</td><td style={{ ...td, color: d.status === "sent" ? GOOD : BAD }}>{d.status}</td>
              <td style={td}>{d.attempts}</td><td style={{ ...td, color: MUTED }}>{d.error ?? ""}</td></tr>)}</tbody>
          </table>}
      </div>
      </Details>
    </section>
  );
}
