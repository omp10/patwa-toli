import { useEffect, useRef, useState } from "react";
import { api, send } from "./api";
import { BAD, Details, GOOD, WARN, Pill, Tabs, istDT, plain, plainText, table, td } from "./ui";

export type AlertItem = { id: number; ts: string; type: string; level: string; message: string };
type Pref = { type: string; label: string; level: string; enabled: boolean };
const LEVEL: Record<string, [string, string]> = { critical: [BAD, "⛔"], warning: [WARN, "⚠"], info: [GOOD, "ℹ"] };
const TONE: Record<string, "bad" | "warn" | "accent"> = { critical: "bad", warning: "warn", info: "accent" };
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
          setToasts(t => [...fresh.slice(0, 3), ...t].slice(0, 3));
          fresh.slice(0, 3).forEach(a => setTimeout(() => setToasts(t => t.filter(x => x.id !== a.id)), 6000));
        }
        last.current = Math.max(last.current ?? 0, fresh[0].id);
        // two polls can overlap on a slow connection: never show the same alert twice
        setItems(i => { const have = new Set(i.map(a => a.id));
          return [...fresh.filter(a => !have.has(a.id)), ...i].sort((a, b) => b.id - a.id).slice(0, 200); });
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

/** Alert types in plain words. */
const ALERT: Record<string, string> = {
  new_a_plus: "A+ setup found", qualified_setup: "Good setup found", buy_call: "Signal: buy CALL", buy_put: "Signal: buy PUT",
  direction_change: "Market direction changed", neutral: "No clear direction", no_trade: "Stay out of the market",
  entry_confirmed: "Trade confirmed", entry_blocked: "Trade blocked by the safety rules", order_executed: "Paper order done",
  order_rejected: "Paper order failed", stop_loss_hit: "Stop-loss hit", target_hit: "Target hit",
  trailing_activated: "Trailing stop started", trailing_updated: "Trailing stop moved", position_closed: "Trade closed",
  daily_loss_limit: "Daily loss limit reached", loss_cooldown: "Paused after losses", kill_switch: "Trading stopped or resumed",
  max_positions: "Too many open trades", duplicate_blocked: "Already holding this trade", insufficient_capital: "Not enough capital",
  contract_liquidity: "Option too hard to trade", expiry_restriction: "Blocked on expiry day",
  data_disconnected: "Market data stopped", data_restored: "Market data is back", data_delay: "Market data is late",
  websocket_disconnected: "Price connection lost", broker_api_failure: "Broker not responding",
  database_failure: "Database problem", system_error: "System error",
};

export function Toasts({ toasts, dismiss }: { toasts: AlertItem[]; dismiss: (id: number) => void }) {
  return <div className="toasts">
    {toasts.map(a => (
      <div key={a.id} className="toast" style={{ borderLeftColor: LEVEL[a.level]?.[0] }}>
        <div style={{ flex: 1, minWidth: 0 }}>
          <div className="toast-type" style={{ color: LEVEL[a.level]?.[0] }}>{plain(ALERT, a.type)}</div>
          <div className="toast-msg">{plainText(a.message)}</div>
        </div>
        <button className="btn-ghost toast-x" aria-label="Dismiss" onClick={() => dismiss(a.id)}>×</button>
      </div>))}
  </div>;
}

export function AlertsPage({ items, canEdit }: { items: AlertItem[]; canEdit: boolean }) {
  const [prefs, setPrefs] = useState<Pref[]>([]);
  const [filter, setFilter] = useState<"" | "critical" | "warning" | "info">("");
  const [err, setErr] = useState("");
  useEffect(() => { api<Pref[]>("/api/alerts/prefs").then(setPrefs).catch(e => setErr(String(e))); }, []);
  const toggle = (p: Pref) => send<Pref[]>("/api/alerts/prefs", "PUT", { [p.type]: !p.enabled }).then(setPrefs)
    .catch(e => setErr(String(e)));
  const shown = filter ? items.filter(a => a.level === filter) : items;
  const on = prefs.filter(p => p.enabled).length;
  return (
    <section className="card">
      <div className="section-head">
        <h2>Latest alerts</h2>
        <div className="right"><Tabs value={filter} onChange={setFilter}
          options={[["", "All"], ["critical", "Urgent"], ["warning", "Warnings"], ["info", "Info"]]} /></div>
      </div>
      {shown.length === 0 ? <div className="empty">No alerts.</div> : (
        <table style={table}><tbody>{shown.map(a => <tr key={a.id}>
          <td style={{ ...td, whiteSpace: "nowrap", color: "var(--text-2)", width: 1 }}>{istDT(a.ts)}</td>
          <td style={{ ...td, width: 1 }}><Pill tone={TONE[a.level]} dot>{LEVEL_TEXT[a.level] ?? a.level}</Pill></td>
          <td style={td}><b>{plain(ALERT, a.type)}</b>
            <div className="muted" style={{ fontSize: 12.5 }}>{plainText(a.message)}</div></td></tr>)}</tbody></table>)}
      <Details title="Which alerts to send" hint={`${on} of ${prefs.length} switched on`}>
        <div className="muted" style={{ fontSize: 12.5, marginBottom: 8 }}>
          {canEdit ? "Applies to everyone, and to Telegram and email." : "Only admins and operators can change these."}</div>
        {err && <div style={{ color: BAD }}>{err}</div>}
        <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fill, minmax(260px, 1fr))", gap: "2px 20px" }}>
          {prefs.map(p => <label key={p.type} style={{ display: "flex", gap: 8, padding: "4px 0", fontSize: 13 }}>
            <input type="checkbox" checked={p.enabled} disabled={!canEdit} onChange={() => toggle(p)} />
            <span>{ALERT[p.type] ?? p.label}</span><span style={{ marginLeft: "auto", color: LEVEL[p.level]?.[0], fontSize: 11 }}>{LEVEL_TEXT[p.level] ?? p.level}</span>
          </label>)}
        </div>
      </Details>
    </section>
  );
}

const LEVEL_TEXT: Record<string, string> = { critical: "Urgent", warning: "Warning", info: "Info" };
