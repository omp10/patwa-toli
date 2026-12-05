import { useEffect, useState } from "react";
import { api, API } from "./api";
import { MtfTable, NiftyChart } from "./Chart";
import { AnalysisPanel } from "./Analysis";
import { DecisionPanel } from "./Decision";
import { TradingPanel } from "./Trading";
import { StatusBar } from "./StatusBar";
import { AlertsPage, Toasts, useAlerts } from "./Alerts";
import { TradesPage } from "./Trades";
import { PerformancePage } from "./Performance";
import { BacktestPage } from "./Backtest";
import { ConfigPage } from "./Config";
import { AccountPage, AuditPage, UsersPage } from "./Users";
import { ReportsPage } from "./Reports";
import { NotificationsPanel } from "./Notify";

type Health = { status: string; env: string; live_trading_enabled: boolean };
type Me = { id: string; email: string; role: string };
type TickRow = { token: string; symbol: string | null; ltp: number; ts: string; source: string;
  prev_close?: number | null; oi?: number | null; volume?: number | null } | null;
type Issue = { kind: string; severity: string; token: string | null; detail: string };
type MarketStatus = { worker_running: boolean; issues: Issue[];
  health: { broker: string; market_open: boolean; entries_blocked: boolean; spot: number | null;
    heartbeat_at: string; last_tick_at: string | null } | null };
type Overview = { universe: { broker: string; atm: number; expiry: string; strike_step: number } | null;
  nifty?: TickRow; vix?: TickRow; future?: TickRow; stocks?: TickRow[] };
type ChainRow = { strike: number; side: "CE" | "PE"; ltp: number | null; bid: number | null; ask: number | null;
  oi: number | null; oi_change: number | null; volume: number | null; iv: number | null; delta: number | null;
  gamma: number | null; theta: number | null; vega: number | null; greeks_source: string | null };
type ChainMeta = { forward: number; forward_source: string; atm_strike: number; atm_iv: number | null;
  t_years: number; computed: number; failed: number; source: string; broker_compare: { n: number; iv_pts?: number } };

const card = { background: "#171a21", borderRadius: 8, padding: 16, marginBottom: 16 } as const;
const fmt = (n: number | null | undefined, d = 2) => (n == null ? "–" : n.toLocaleString("en-IN", { maximumFractionDigits: d }));
const age = (iso?: string | null) => (iso ? `${Math.max(0, Math.round((Date.now() - Date.parse(iso)) / 1000))}s ago` : "never");

function Quote({ label, t }: { label: string; t?: TickRow }) {
  const chg = t?.prev_close ? (t.ltp / t.prev_close - 1) * 100 : null;
  return (
    <div style={{ flex: 1, minWidth: 160 }}>
      <div style={{ opacity: 0.6, fontSize: 12 }}>{label}</div>
      <div style={{ fontSize: 22, fontWeight: 600 }}>{fmt(t?.ltp)}</div>
      <div style={{ fontSize: 12, color: chg == null ? "#aaa" : chg >= 0 ? "#4ade80" : "#f87171" }}>
        {chg == null ? "" : `${chg >= 0 ? "+" : ""}${chg.toFixed(2)}%`}
      </div>
      <div style={{ fontSize: 11, opacity: 0.5 }}>{t ? `${t.source} · ${age(t.ts)}` : "no data"}</div>
    </div>
  );
}

function Market() {
  const [status, setStatus] = useState<MarketStatus | null>(null);
  const [ov, setOv] = useState<Overview | null>(null);
  const [chain, setChain] = useState<{ ts: string | null; rows: ChainRow[] }>({ ts: null, rows: [] });
  const [meta, setMeta] = useState<ChainMeta | null>(null);

  useEffect(() => {
    const load = () => {
      api<MarketStatus>("/api/market/status").then(setStatus).catch(() => {});
      api<Overview>("/api/market/overview").then(setOv).catch(() => {});
      api<{ ts: string | null; rows: ChainRow[] }>("/api/market/chain").then(setChain).catch(() => {});
      api<ChainMeta>("/api/greeks/meta").then(setMeta).catch(() => {});
    };
    load();
    const id = setInterval(load, 3000);
    return () => clearInterval(id);
  }, []);

  const h = status?.health;
  const strikes = [...new Set(chain.rows.map(r => r.strike))].sort((a, b) => a - b);
  const get = (k: number, s: string) => chain.rows.find(r => r.strike === k && r.side === s);

  return (
    <>
      <div style={{ ...card, borderLeft: `4px solid ${!h ? "#888" : h.entries_blocked ? "#f87171" : "#4ade80"}` }}>
        <b>Market data</b>{" "}
        {!status?.worker_running ? "worker not running" :
          `${h!.broker} · market ${h!.market_open ? "open" : "closed"} · heartbeat ${age(h!.heartbeat_at)} · ` +
          (h!.entries_blocked ? "NEW ENTRIES BLOCKED" : "data OK")}
        {h?.broker === "mock" && <div style={{ color: "#fbbf24", fontSize: 12 }}>Synthetic mock data, not real prices</div>}
        {status?.issues.slice(0, 6).map((i, n) => (
          <div key={n} style={{ fontSize: 12, color: i.severity === "critical" ? "#f87171" : "#fbbf24" }}>
            {i.severity} · {i.kind} {i.token ?? ""} · {i.detail}
          </div>
        ))}
      </div>

      <div style={{ ...card, display: "flex", gap: 16, flexWrap: "wrap" }}>
        <Quote label="NIFTY 50" t={ov?.nifty} />
        <Quote label="NIFTY FUT" t={ov?.future} />
        <Quote label="INDIA VIX" t={ov?.vix} />
        <div style={{ flex: 1, minWidth: 160, fontSize: 13 }}>
          <div style={{ opacity: 0.6, fontSize: 12 }}>Option chain</div>
          ATM {fmt(ov?.universe?.atm, 0)} · step {ov?.universe?.strike_step}<br />
          expiry {ov?.universe?.expiry ?? "–"}<br />
          <span style={{ fontSize: 11, opacity: 0.5 }}>snapshot {age(chain.ts)}</span>
        </div>
      </div>

      <NiftyChart />
      <MtfTable />
      <AnalysisPanel />

      <div style={{ ...card, overflowX: "auto" }}>
        <b>Option chain</b>{" "}
        {meta && <span style={{ fontSize: 12, opacity: 0.8 }}>
          forward {fmt(meta.forward)} ({meta.forward_source}) · ATM IV {fmt(meta.atm_iv, 1)}% ·{" "}
          {fmt(meta.t_years * 365, 2)} days to expiry · Greeks: {meta.source}
          {meta.failed > 0 && ` · IV failed for ${meta.failed}`}
          {meta.broker_compare?.n > 0 && ` · vs broker IV ±${fmt(meta.broker_compare.iv_pts, 1)}`}
        </span>}
        <table style={{ width: "100%", fontSize: 12, borderCollapse: "collapse", marginTop: 8, textAlign: "right" }}>
          <thead style={{ opacity: 0.6 }}>
            <tr><th>CE OI</th><th>ΔOI</th><th>Vol</th><th>Vega</th><th>Theta</th><th>Gamma</th><th>IV</th><th>Delta</th><th>Bid/Ask</th><th>LTP</th>
              <th style={{ textAlign: "center" }}>Strike</th>
              <th>LTP</th><th>Bid/Ask</th><th>Delta</th><th>IV</th><th>Gamma</th><th>Theta</th><th>Vega</th><th>Vol</th><th>ΔOI</th><th>PE OI</th></tr>
          </thead>
          <tbody>
            {strikes.map(k => {
              const c = get(k, "CE"), p = get(k, "PE");
              const atm = k === ov?.universe?.atm;
              return (
                <tr key={k} style={{ background: atm ? "#26303f" : undefined }}>
                  <td>{fmt(c?.oi, 0)}</td><td>{fmt(c?.oi_change, 0)}</td><td>{fmt(c?.volume, 0)}</td>
                  <td>{fmt(c?.vega)}</td><td>{fmt(c?.theta)}</td><td>{fmt(c?.gamma, 4)}</td>
                  <td>{fmt(c?.iv, 1)}</td><td>{fmt(c?.delta)}</td>
                  <td>{fmt(c?.bid)}/{fmt(c?.ask)}</td><td><b>{fmt(c?.ltp)}</b></td>
                  <td style={{ textAlign: "center", fontWeight: 600 }}>{k}</td>
                  <td><b>{fmt(p?.ltp)}</b></td><td>{fmt(p?.bid)}/{fmt(p?.ask)}</td>
                  <td>{fmt(p?.delta)}</td><td>{fmt(p?.iv, 1)}</td><td>{fmt(p?.gamma, 4)}</td>
                  <td>{fmt(p?.theta)}</td><td>{fmt(p?.vega)}</td><td>{fmt(p?.volume, 0)}</td>
                  <td>{fmt(p?.oi_change, 0)}</td><td>{fmt(p?.oi, 0)}</td>
                </tr>
              );
            })}
          </tbody>
        </table>
        {!strikes.length && <div style={{ opacity: 0.6 }}>No snapshot yet</div>}
      </div>
    </>
  );
}

const PAGES: [string, string, (role: string) => boolean][] = [
  ["dashboard", "Dashboard", () => true], ["trades", "Trades", () => true], ["performance", "Performance", () => true],
  ["backtest", "Backtesting", () => true], ["reports", "Reports", () => true],
  ["alerts", "Alerts", () => true], ["config", "Configuration", () => true], ["users", "Users", r => r === "admin"],
  ["audit", "Audit log", r => r === "admin"], ["account", "Account", () => true],
];

export default function App() {
  const [health, setHealth] = useState<Health | null>(null);
  const [me, setMe] = useState<Me | null>(null);
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState("");
  const [page, setPage] = useState(location.hash.slice(1) || "dashboard");

  const loadUser = () => api<Me>("/api/auth/me").then(setMe).catch(() => setMe(null));

  useEffect(() => {
    const ping = () => api<Health>("/api/health").then(h => { setHealth(h); setError(e => e.startsWith("API unreachable") ? "" : e); })
      .catch(() => { setHealth(null); setError("API unreachable, retrying…"); });
    ping();
    const hid = setInterval(ping, 10000);
    loadUser();
    const expired = () => { setMe(null); setError("Your session ended (signed out, or your access changed). Please sign in again."); };
    const nav = () => setPage(location.hash.slice(1) || "dashboard");
    window.addEventListener("auth-expired", expired);
    window.addEventListener("hashchange", nav);
    return () => { clearInterval(hid); window.removeEventListener("auth-expired", expired); window.removeEventListener("hashchange", nav); };
  }, []);

  async function login(e: React.FormEvent) {
    e.preventDefault();
    setError("");
    const res = await fetch(`${API}/api/auth/login`, { method: "POST", body: new URLSearchParams({ username: email, password }) });
    if (!res.ok) return setError("Login failed");
    localStorage.setItem("token", (await res.json()).access_token);
    setPassword("");
    loadUser();
  }
  const setToken = (t: string | null) => {
    if (t) localStorage.setItem("token", t); else { localStorage.removeItem("token"); setMe(null); }
  };

  return (
    <main style={{ maxWidth: 1400, margin: "0 auto", padding: 24 }}>
      <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 12 }}>
        <h1 style={{ margin: 0, fontSize: 22 }}>PATWA TOLI A+ ULTRA</h1>
        <div style={{ fontSize: 13, opacity: 0.8 }}>
          {health ? `${health.status} · ${health.env} · PAPER ONLY` : "connecting…"}
          {me && <> · {me.email} ({me.role}){" "}
            <button onClick={() => setToken(null)}>Logout</button></>}
        </div>
      </div>
      {error && <div style={{ ...card, color: "#ff6b6b" }}>{error}</div>}
      {!me ? (
        <form onSubmit={login} style={card}>
          <b>Sign in</b><br /><br />
          <input placeholder="email" value={email} onChange={e => setEmail(e.target.value)} />{" "}
          <input placeholder="password" type="password" value={password} onChange={e => setPassword(e.target.value)} />{" "}
          <button>Login</button>
        </form>
      ) : <Shell me={me} page={page} setToken={setToken} />}
    </main>
  );
}

function Shell({ me, page, setToken }: { me: Me; page: string; setToken: (t: string | null) => void }) {
  const alerts = useAlerts();
  const allowed = PAGES.filter(p => p[2](me.role));
  const current = allowed.some(p => p[0] === page) ? page : "dashboard";
  useEffect(() => { if (current === "alerts") alerts.markSeen(); }, [current, alerts.items.length]);
  const canOperate = me.role === "admin" || me.role === "operator";
  return <>
    <StatusBar />
    <nav style={{ display: "flex", gap: 4, marginBottom: 16, flexWrap: "wrap", borderBottom: "1px solid #2a2f3a" }}>
      {allowed.map(([id, label]) => <a key={id} href={`#${id}`} style={{ padding: "8px 14px", color: "#e6e6e6",
        textDecoration: "none", borderBottom: current === id ? "2px solid #60a5fa" : "2px solid transparent",
        opacity: current === id ? 1 : 0.7 }}>{label}{id === "alerts" && alerts.unread > 0 &&
          <span style={{ marginLeft: 6, background: "#b91c1c", borderRadius: 9, padding: "0 6px", fontSize: 11 }}>{alerts.unread}</span>}</a>)}
    </nav>
    {current === "dashboard" && <>
      <TradingPanel canOperate={canOperate} />
      <DecisionPanel />
      <Market />
    </>}
    {current === "trades" && <TradesPage />}
    {current === "performance" && <PerformancePage />}
    {current === "backtest" && <BacktestPage canRun={canOperate} isAdmin={me.role === "admin"} />}
    {current === "reports" && <ReportsPage />}
    {current === "alerts" && <><AlertsPage items={alerts.items} canEdit={canOperate} /><NotificationsPanel isAdmin={me.role === "admin"} /></>}
    {current === "config" && <ConfigPage isAdmin={me.role === "admin"} />}
    {current === "users" && <UsersPage meId={me.id} />}
    {current === "audit" && <AuditPage />}
    {current === "account" && <AccountPage email={me.email} onToken={setToken} />}
    <Toasts toasts={alerts.toasts} dismiss={alerts.dismiss} />
  </>;
}
