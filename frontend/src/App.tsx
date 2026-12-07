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
import { MonitorPage } from "./Monitor";
import { AccountPage, AuditPage, UsersPage } from "./Users";
import { ReportsPage } from "./Reports";
import { NotificationsPanel } from "./Notify";
import { Icon, Pill } from "./ui";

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

const fmt = (n: number | null | undefined, d = 2) => (n == null ? "–" : n.toLocaleString("en-IN", { maximumFractionDigits: d }));
const age = (iso?: string | null) => (iso ? `${Math.max(0, Math.round((Date.now() - Date.parse(iso)) / 1000))}s ago` : "never");

function Quote({ label, t }: { label: string; t?: TickRow }) {
  const chg = t?.prev_close ? (t.ltp / t.prev_close - 1) * 100 : null;
  return (
    <div style={{ flex: 1, minWidth: 160 }}>
      <div style={{ opacity: 0.6, fontSize: 12 }}>{label}</div>
      <div style={{ fontSize: 22, fontWeight: 600 }}>{fmt(t?.ltp)}</div>
      <div style={{ fontSize: 12, color: chg == null ? "var(--text-2)" : chg >= 0 ? "var(--good)" : "var(--bad)" }}>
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
      <div className="card" style={{ borderLeft: `4px solid ${!h ? "var(--text-muted)" : h.entries_blocked ? "var(--bad)" : "var(--good)"}` }}>
        <b>Market data</b>{" "}
        {!status?.worker_running ? "worker not running" :
          `${h!.broker} · market ${h!.market_open ? "open" : "closed"} · heartbeat ${age(h!.heartbeat_at)} · ` +
          (h!.entries_blocked ? "NEW ENTRIES BLOCKED" : "data OK")}
        {h?.broker === "mock" && <div style={{ color: "var(--warn)", fontSize: 12 }}>Synthetic mock data, not real prices</div>}
        {status?.issues.slice(0, 6).map((i, n) => (
          <div key={n} style={{ fontSize: 12, color: i.severity === "critical" ? "var(--bad)" : "var(--warn)" }}>
            {i.severity} · {i.kind} {i.token ?? ""} · {i.detail}
          </div>
        ))}
      </div>

      <div className="card" style={{ display: "flex", gap: 16, flexWrap: "wrap" }}>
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

      <div className="card" style={{ overflowX: "auto" }}>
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
                <tr key={k} style={{ background: atm ? "var(--accent-soft)" : undefined }}>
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

type Page = { id: string; label: string; group: string; sub: string; icon: keyof typeof Icon; allow: (role: string) => boolean };
const PAGES: Page[] = [
  { id: "dashboard", label: "Dashboard", group: "Trading", sub: "Live market, decision engine and paper positions", icon: "dashboard", allow: () => true },
  { id: "trades", label: "Trades", group: "Trading", sub: "Every paper trade with its orders and events", icon: "trades", allow: () => true },
  { id: "performance", label: "Performance", group: "Trading", sub: "Equity curve, win rate and breakdowns", icon: "performance", allow: () => true },
  { id: "backtest", label: "Backtesting", group: "Research", sub: "Replay the strategy over history, minute by minute", icon: "backtest", allow: () => true },
  { id: "reports", label: "Reports", group: "Research", sub: "Reports with PDF, Excel and CSV export", icon: "reports", allow: () => true },
  { id: "alerts", label: "Alerts", group: "System", sub: "Alert history, preferences and Telegram/email delivery", icon: "alerts", allow: () => true },
  { id: "monitor", label: "Connection & delays", group: "System", sub: "Broker link, reconnects and tick-to-order latency", icon: "monitor", allow: () => true },
  { id: "config", label: "Configuration", group: "System", sub: "Versioned strategy weights, thresholds and risk limits", icon: "config", allow: () => true },
  { id: "users", label: "Users", group: "System", sub: "Accounts, roles and sessions", icon: "users", allow: r => r === "admin" },
  { id: "audit", label: "Audit log", group: "System", sub: "Who changed what, and when", icon: "audit", allow: r => r === "admin" },
  { id: "account", label: "Settings", group: "System", sub: "Appearance, password and sessions", icon: "account", allow: () => true },
];

export default function App() {
  const [health, setHealth] = useState<Health | null>(null);
  const [me, setMe] = useState<Me | null>(null);
  const [checked, setChecked] = useState(false);
  const [error, setError] = useState("");
  const [page, setPage] = useState(location.hash.slice(1) || "dashboard");

  const loadUser = () => api<Me>("/api/auth/me").then(setMe).catch(() => setMe(null)).finally(() => setChecked(true));

  useEffect(() => {
    const ping = () => api<Health>("/api/health").then(h => { setHealth(h); setError(e => e.startsWith("Server unreachable") ? "" : e); })
      .catch(() => { setHealth(null); setError("Server unreachable, retrying…"); });
    ping();
    const hid = setInterval(ping, 10000);
    if (localStorage.getItem("token")) loadUser(); else setChecked(true);
    const expired = () => { setMe(null); setError("Your session ended (signed out, or your access changed). Please sign in again."); };
    const nav = () => setPage(location.hash.slice(1) || "dashboard");
    window.addEventListener("auth-expired", expired);
    window.addEventListener("hashchange", nav);
    return () => { clearInterval(hid); window.removeEventListener("auth-expired", expired); window.removeEventListener("hashchange", nav); };
  }, []);

  const setToken = (t: string | null) => {
    if (t) localStorage.setItem("token", t); else { localStorage.removeItem("token"); setMe(null); }
  };
  if (!checked) return null;
  if (!me) return <SignIn health={health} error={error} setError={setError} onSignedIn={loadUser} />;
  return <Shell me={me} page={page} health={health} error={error} setToken={setToken} />;
}

function Sparkline() {
  // decorative price path for the sign-in panel
  const pts = [62, 58, 64, 55, 57, 49, 52, 44, 47, 41, 45, 36, 39, 33, 37, 29, 31, 24, 28, 20, 23, 17, 19, 12];
  const d = pts.map((y, i) => `${i ? "L" : "M"}${(i / (pts.length - 1)) * 100},${y}`).join(" ");
  return (
    <svg className="auth-chart" viewBox="0 0 100 70" preserveAspectRatio="none">
      <defs><linearGradient id="sg" x1="0" x2="0" y1="0" y2="1">
        <stop offset="0" stopColor="#4c8dff" stopOpacity=".35" /><stop offset="1" stopColor="#4c8dff" stopOpacity="0" /></linearGradient></defs>
      <path d={`${d} L100,70 L0,70 Z`} fill="url(#sg)" />
      <path d={d} fill="none" stroke="#6ea4ff" strokeWidth=".6" vectorEffect="non-scaling-stroke" />
    </svg>
  );
}

function SignIn({ health, error, setError, onSignedIn }: { health: Health | null; error: string;
  setError: (e: string) => void; onSignedIn: () => void }) {
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [show, setShow] = useState(false);
  const [busy, setBusy] = useState(false);
  async function login(e: React.FormEvent) {
    e.preventDefault();
    setError(""); setBusy(true);
    try {
      const res = await fetch(`${API}/api/auth/login`, { method: "POST", body: new URLSearchParams({ username: email, password }) });
      if (!res.ok) { setError(res.status === 429 ? "Too many attempts. Wait a minute and try again." : "Incorrect email or password."); return; }
      localStorage.setItem("token", (await res.json()).access_token);
      setPassword("");
      onSignedIn();
    } catch {
      setError("Server unreachable. Check that the backend is running.");
    } finally { setBusy(false); }
  }
  return (
    <div className="auth">
      <div className="auth-hero">
        <div className="brand" style={{ padding: 0 }}>
          <div className="brand-mark">PT</div>
          <div><div className="brand-name">PATWA TOLI A+ ULTRA</div><div className="brand-sub">NIFTY options intelligence</div></div>
        </div>
        <h1>Trade the setup,<br />not the noise.</h1>
        <p>Ten-parameter NIFTY analysis, graded setups and disciplined paper execution, with every decision explained and replayable.</p>
        <div className="auth-features">
          <div className="auth-feature">{Icon.bolt}<div><b>A+ setup detection</b>Bullish and bearish scores across 3/5/10-minute timeframes, with no-trade filters.</div></div>
          <div className="auth-feature">{Icon.shield}<div><b>Risk first</b>Position sizing, daily loss limit, cooldowns and a kill switch on every entry.</div></div>
          <div className="auth-feature">{Icon.chart}<div><b>Proof, not promises</b>Backtests, follow-through stats and full decision replay.</div></div>
        </div>
        <Sparkline />
        <div className="auth-foot">Paper trading only. Live order placement is disabled in this release.</div>
      </div>
      <div className="auth-panel">
        <form className="auth-card" onSubmit={login}>
          <h2>Sign in</h2>
          <div className="muted" style={{ fontSize: 13.5 }}>Use the account your administrator gave you.</div>
          <label className="field"><span className="field-label">Email</span>
            <input type="email" autoComplete="username" autoFocus required value={email} onChange={e => setEmail(e.target.value)}
              placeholder="you@company.com" /></label>
          <label className="field"><span className="field-label">Password</span>
            <span className="pw-wrap" style={{ display: "block" }}>
              <input type={show ? "text" : "password"} autoComplete="current-password" required value={password}
                onChange={e => setPassword(e.target.value)} placeholder="••••••••" style={{ paddingRight: 64 }} />
              <button type="button" className="btn-ghost pw-toggle" onClick={() => setShow(!show)}>{show ? "Hide" : "Show"}</button>
            </span></label>
          {error && <div className="alert alert-bad">{error}</div>}
          <button className="btn-primary auth-submit" disabled={busy || !email || !password}>
            {busy && <span className="spinner" />}{busy ? "Signing in…" : "Sign in"}</button>
          <div style={{ marginTop: 22, display: "flex", gap: 8, flexWrap: "wrap" }}>
            <Pill tone={health ? "good" : "bad"} dot>{health ? "Server online" : "Server offline"}</Pill>
            {health && <Pill>{health.env}</Pill>}
            <Pill tone="warn">Paper only</Pill>
          </div>
        </form>
      </div>
    </div>
  );
}

function SessionPill() {
  const [s, setS] = useState<{ open: boolean; broker: string; blocked: boolean } | null>(null);
  useEffect(() => {
    const load = () => api<MarketStatus>("/api/market/status").then(m => setS(m.health ? {
      open: m.health.market_open, broker: m.health.broker, blocked: m.health.entries_blocked } : null)).catch(() => {});
    load();
    const id = setInterval(load, 5000);
    return () => clearInterval(id);
  }, []);
  if (!s) return <Pill tone="bad" dot>Market data offline</Pill>;
  return <>
    <Pill tone={s.open ? "good" : undefined} dot live={s.open}>{s.open ? "Market open" : "Market closed"}</Pill>
    {s.blocked && <Pill tone="bad" dot>Entries blocked</Pill>}
    {s.broker === "mock" && <Pill tone="warn">Mock data</Pill>}
  </>;
}

function Shell({ me, page, health, error, setToken }: { me: Me; page: string; health: Health | null; error: string;
  setToken: (t: string | null) => void }) {
  const alerts = useAlerts();
  const allowed = PAGES.filter(p => p.allow(me.role));
  const cur = allowed.find(p => p.id === page) ?? allowed[0];
  const current = cur.id;
  useEffect(() => { if (current === "alerts") alerts.markSeen(); }, [current, alerts.items.length]);
  useEffect(() => { document.title = `${cur.label} · PATWA TOLI`; }, [cur.label]);
  const canOperate = me.role === "admin" || me.role === "operator";
  const groups = [...new Set(allowed.map(p => p.group))];
  // phones: the sidebar is a drawer, closed again whenever the page changes
  const [navOpen, setNavOpen] = useState(false);
  useEffect(() => { setNavOpen(false); window.scrollTo(0, 0); }, [current]);
  return (
    <div className={`app${navOpen ? " nav-open" : ""}`}>
      <div className="nav-backdrop" onClick={() => setNavOpen(false)} />
      <aside className="sidebar">
        <div className="brand">
          <div className="brand-mark">PT</div>
          <div><div className="brand-name">PATWA TOLI</div><div className="brand-sub">A+ ULTRA · NIFTY options</div></div>
        </div>
        {groups.map(g => <div className="nav-group" key={g}>
          <div className="nav-label">{g}</div>
          {allowed.filter(p => p.group === g).map(p =>
            <a key={p.id} href={`#${p.id}`} className={`nav-item${current === p.id ? " active" : ""}`}>
              {Icon[p.icon]}{p.label}
              {p.id === "alerts" && alerts.unread > 0 && <span className="nav-badge">{alerts.unread}</span>}
            </a>)}
        </div>)}
        <div className="sidebar-foot">
          <div className="user-chip">
            <div className="avatar">{me.email.slice(0, 2).toUpperCase()}</div>
            <div className="user-meta"><div className="user-email" title={me.email}>{me.email}</div>
              <div className="user-role">{me.role}</div></div>
            <button className="btn-ghost" title="Sign out" onClick={() => setToken(null)}
              style={{ padding: 6, display: "grid", placeItems: "center" }}>
              <span style={{ width: 17, height: 17, display: "block" }}>{Icon.logout}</span></button>
          </div>
        </div>
      </aside>
      <div className="main">
        <header className="topbar">
          <button className="menu-btn btn-ghost" aria-label="Open menu" onClick={() => setNavOpen(true)}>
            <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round"><path d="M4 7h16M4 12h16M4 17h16" /></svg>
          </button>
          <div className="topbar-title">
            <h1 className="page-title">{cur.label}</h1>
            <div className="page-sub">{cur.sub}</div>
          </div>
          <div className="topbar-right">
            <SessionPill />
            <Pill tone="warn">PAPER</Pill>
            {health && health.env !== "paper" && <Pill>{health.env}</Pill>}
          </div>
        </header>
        <div className="content">
          {error && <div className="alert alert-bad" style={{ marginTop: 0, marginBottom: 16 }}>{error}</div>}
          <StatusBar />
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
          {current === "monitor" && <MonitorPage />}
          {current === "config" && <ConfigPage isAdmin={me.role === "admin"} />}
          {current === "users" && <UsersPage meId={me.id} />}
          {current === "audit" && <AuditPage />}
          {current === "account" && <AccountPage email={me.email} onToken={setToken} />}
        </div>
      </div>
      <Toasts toasts={alerts.toasts} dismiss={alerts.dismiss} />
    </div>
  );
}
