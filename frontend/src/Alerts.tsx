import { useEffect, useRef, useState } from "react";
import { api, send } from "./api";
import { BAD, GOOD, WARN, btn, card, istDT, table, td, th } from "./ui";

export type AlertItem = { id: number; ts: string; type: string; level: string; message: string };
type Pref = { type: string; label: string; level: string; enabled: boolean };
const LEVEL: Record<string, [string, string]> = { critical: [BAD, "⛔"], warning: [WARN, "⚠"], info: [GOOD, "ℹ"] };
const SEEN = "alerts_seen_id";

/** Polls for new alerts; shows toasts for new ones and an unread count. */
export function useAlerts() {
  const [items, setItems] = useState<AlertItem[]>([]);
  const [toasts, setToasts] = useState<AlertItem[]>([]);
  const last = useRef<number | null>(null);
  const [seen, setSeen] = useState(Number(localStorage.getItem(SEEN) ?? 0));
  useEffect(() => {
    const load = async () => {
      try {
        const fresh = await api<AlertItem[]>(`/api/alerts?after_id=${last.current ?? 0}&limit=50`);
        if (!fresh.length) return;
        if (last.current !== null) {          // not on first load: only alerts that arrive while open
          setToasts(t => [...fresh.slice(0, 3), ...t].slice(0, 4));
          fresh.slice(0, 3).forEach(a => setTimeout(() => setToasts(t => t.filter(x => x.id !== a.id)), 8000));
        }
        last.current = fresh[0].id;
        setItems(i => [...fresh, ...i].slice(0, 200));
      } catch { /* offline */ }
    };
    load();
    const id = setInterval(load, 3000);
    return () => clearInterval(id);
  }, []);
  const unread = items.filter(a => a.id > seen).length;
  const markSeen = () => { const top = items[0]?.id ?? 0; localStorage.setItem(SEEN, String(top)); setSeen(top); };
  return { items, toasts, unread, markSeen, dismiss: (id: number) => setToasts(t => t.filter(x => x.id !== id)) };
}

export function Toasts({ toasts, dismiss }: { toasts: AlertItem[]; dismiss: (id: number) => void }) {
  return <div style={{ position: "fixed", right: 16, bottom: 16, display: "flex", flexDirection: "column", gap: 8, zIndex: 10 }}>
    {toasts.map(a => (
      <div key={a.id} onClick={() => dismiss(a.id)} style={{ background: "#1f2430", borderLeft: `4px solid ${LEVEL[a.level]?.[0]}`,
        padding: "8px 12px", borderRadius: 6, maxWidth: 380, cursor: "pointer", boxShadow: "0 4px 12px #0008" }}>
        <div style={{ fontSize: 11, opacity: 0.6 }}>{LEVEL[a.level]?.[1]} {a.type.replace(/_/g, " ")}</div>{a.message}
      </div>))}
  </div>;
}

export function AlertsPage({ items, canEdit }: { items: AlertItem[]; canEdit: boolean }) {
  const [prefs, setPrefs] = useState<Pref[]>([]);
  const [filter, setFilter] = useState("");
  const [err, setErr] = useState("");
  useEffect(() => { api<Pref[]>("/api/alerts/prefs").then(setPrefs).catch(e => setErr(String(e))); }, []);
  const toggle = (p: Pref) => send<Pref[]>("/api/alerts/prefs", "PUT", { [p.type]: !p.enabled }).then(setPrefs)
    .catch(e => setErr(String(e)));
  const shown = filter ? items.filter(a => a.level === filter) : items;
  return (
    <div style={{ display: "flex", gap: 16, flexWrap: "wrap", alignItems: "flex-start" }}>
      <div style={{ ...card, flex: 2, minWidth: 420 }}>
        <div style={{ display: "flex", justifyContent: "space-between", marginBottom: 8 }}>
          <b>Alerts</b>
          <select value={filter} onChange={e => setFilter(e.target.value)} style={btn}>
            <option value="">All levels</option><option value="critical">Critical</option>
            <option value="warning">Warning</option><option value="info">Info</option>
          </select>
        </div>
        {shown.length === 0 ? <div style={{ opacity: 0.6 }}>No alerts yet</div> : (
          <table style={table}><thead><tr><th style={th}>Time</th><th style={th}>Level</th><th style={th}>Type</th><th style={th}>Message</th></tr></thead>
            <tbody>{shown.map(a => <tr key={a.id}>
              <td style={td}>{istDT(a.ts)}</td>
              <td style={{ ...td, color: LEVEL[a.level]?.[0] }}>{LEVEL[a.level]?.[1]} {a.level}</td>
              <td style={td}>{a.type.replace(/_/g, " ")}</td><td style={td}>{a.message}</td></tr>)}</tbody></table>)}
      </div>
      <div style={{ ...card, flex: 1, minWidth: 280 }}>
        <b>Notify me about</b>
        <div style={{ fontSize: 12, opacity: 0.6, margin: "4px 0 8px" }}>
          {canEdit ? "Applies to every user and, from Phase 9, to Telegram/email." : "Admins and operators can change these."}</div>
        {err && <div style={{ color: BAD }}>{err}</div>}
        {prefs.map(p => <label key={p.type} style={{ display: "flex", gap: 8, padding: "3px 0", fontSize: 13 }}>
          <input type="checkbox" checked={p.enabled} disabled={!canEdit} onChange={() => toggle(p)} />
          <span>{p.label}</span><span style={{ marginLeft: "auto", color: LEVEL[p.level]?.[0], fontSize: 11 }}>{p.level}</span>
        </label>)}
      </div>
    </div>
  );
}
