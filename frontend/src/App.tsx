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
import { Banner, Details, Icon, Pill } from "./ui";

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

/** Shown only when market data has a problem; silence means data is fine. */
function MarketProblems() {
  const [status, setStatus] = useState<MarketStatus | null>(null);
  useEffect(() => {
    const load = () => api<MarketStatus>("/api/market/status").then(setStatus).catch(() => {});
    load();
    const id = setInterval(load, 5000);
    return () => clearInterval(id);
  }, []);
  if (!status) return null;
  const h = status.health;
  const critical = status.issues.filter(i => i.severity === "critical");
  return <>
    {!status.worker_running && <Banner tone="bad"><b>Market data is not running.</b> No prices are coming in, so no signals or trades.</Banner>}
    {h?.broker === "mock" && <Banner tone="warn"><b>Practice data:</b> prices are simulated, not from the real market.</Banner>}
    {status.worker_running && h?.entries_blocked && <Banner tone="bad">
      <b>Market data problem, new trades paused.</b> {critical.slice(0, 2).map(i => i.detail).join(" · ")}
      {" "}<a href="#monitor">Check connection →</a></Banner>}
  </>;
}

function OptionChain() {
  const [ov, setOv] = useState<Overview | null>(null);
  const [chain, setChain] = useState<{ ts: string | null; rows: ChainRow[] }>({ ts: null, rows: [] });
  const [meta, setMeta] = useState<ChainMeta | null>(null);
  const [greeks, setGreeks] = useState(false);
  useEffect(() => {
    const load = () => {
      api<Overview>("/api/market/overview").then(setOv).catch(() => {});
      api<{ ts: string | null; rows: ChainRow[] }>("/api/market/chain").then(setChain).catch(() => {});
      api<ChainMeta>("/api/greeks/meta").then(setMeta).catch(() => {});
    };
    load();
    const id = setInterval(load, 5000);
    return () => clearInterval(id);
  }, []);
  const strikes = [...new Set(chain.rows.map(r => r.strike))].sort((a, b) => a - b);
  const get = (k: number, s: string) => chain.rows.find(r => r.strike === k && r.side === s);
  if (!strikes.length) return <div className="empty">No option-chain data yet.</div>;
  const atm = ov?.universe?.atm;
  const ceCols = greeks ? ["OI", "OI change", "Volume", "IV", "Delta", "Theta", "Bid / Ask", "Price"] : ["OI", "OI change", "Price"];
  return <>
    <div style={{ display: "flex", gap: 12, alignItems: "center", flexWrap: "wrap", fontSize: 13, marginBottom: 8 }}>
      <span>Expiry <b>{ov?.universe?.expiry ?? "–"}</b> · ATM strike <b>{fmt(atm, 0)}</b>
        {meta && <> · ATM IV {fmt(meta.atm_iv, 1)}% · {fmt(meta.t_years * 365, 1)} days left</>}</span>
      <span className="muted">updated {age(chain.ts)}</span>
      <label style={{ marginLeft: "auto" }}><input type="checkbox" checked={greeks} onChange={e => setGreeks(e.target.checked)} /> Show Greeks and volume</label>
    </div>
    <div style={{ overflowX: "auto" }}>
      <table style={{ fontSize: 12.5, textAlign: "right" }}>
        <thead>
          <tr><th colSpan={ceCols.length} style={{ textAlign: "center", color: "var(--good)" }}>CALL</th><th />
            <th colSpan={ceCols.length} style={{ textAlign: "center", color: "var(--bad)" }}>PUT</th></tr>
          <tr>{ceCols.map(c => <th key={`c${c}`} className="num-r">{c}</th>)}<th style={{ textAlign: "center" }}>Strike</th>
            {[...ceCols].reverse().map(c => <th key={`p${c}`} className="num-r">{c}</th>)}</tr>
        </thead>
        <tbody>
          {strikes.map(k => {
            const c = get(k, "CE"), p = get(k, "PE");
            const cells = (r?: ChainRow) => greeks
              ? [fmt(r?.oi, 0), fmt(r?.oi_change, 0), fmt(r?.volume, 0), fmt(r?.iv, 1), fmt(r?.delta), fmt(r?.theta), `${fmt(r?.bid)} / ${fmt(r?.ask)}`, fmt(r?.ltp)]
              : [fmt(r?.oi, 0), fmt(r?.oi_change, 0), fmt(r?.ltp)];
            const ce = cells(c), pe = cells(p).reverse();
            return (
              <tr key={k} style={{ background: k === atm ? "var(--accent-soft)" : undefined }}>
                {ce.map((v, i) => <td key={i} style={{ fontWeight: i === ce.length - 1 ? 600 : undefined }}>{v}</td>)}
                <td style={{ textAlign: "center", fontWeight: 700 }}>{k}{k === atm && <div className="muted" style={{ fontSize: 10 }}>ATM</div>}</td>
                {pe.map((v, i) => <td key={i} style={{ fontWeight: i === 0 ? 600 : undefined }}>{v}</td>)}
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
    <div className="muted" style={{ fontSize: 12, marginTop: 6 }}>OI = open interest (contracts held). The highlighted row is the strike nearest to NIFTY.</div>
  </>;
}

/** Dashboard bottom: the deep detail, all folded. */
function MarketDetails() {
  return (
    <section className="card">
      <div className="section-head"><h2>Behind the signal</h2>
        <span className="muted" style={{ fontSize: 12.5 }}>Open only what you need</span></div>
      <Details title="The 10 checks" hint="what each check sees, and which option would be bought" open={false}>
        <AnalysisPanel />
      </Details>
      <Details title="All timeframes" hint="trend on 1m to 4h candles">
        <MtfTable />
      </Details>
      <Details title="Option chain" hint="prices and open interest by strike">
        <OptionChain />
      </Details>
    </section>
  );
}

type Page = { id: string; label: string; group: string; sub: string; icon: keyof typeof Icon; allow: (role: string) => boolean };
const PAGES: Page[] = [
  { id: "dashboard", label: "Dashboard", group: "Trading", sub: "What the system sees and does right now", icon: "dashboard", allow: () => true },
  { id: "trades", label: "Trades", group: "Trading", sub: "Every paper trade, open and closed", icon: "trades", allow: () => true },
  { id: "performance", label: "Results", group: "Trading", sub: "How the strategy has done so far", icon: "performance", allow: () => true },
  { id: "backtest", label: "Backtest", group: "Research", sub: "Test the strategy on past market data", icon: "backtest", allow: () => true },
  { id: "reports", label: "Reports", group: "Research", sub: "View or download reports as PDF, Excel or CSV", icon: "reports", allow: () => true },
  { id: "alerts", label: "Alerts", group: "Settings", sub: "Messages from the system, and where they are sent", icon: "alerts", allow: () => true },
  { id: "config", label: "Strategy settings", group: "Settings", sub: "Risk limits, score thresholds and other rules", icon: "config", allow: () => true },
  { id: "monitor", label: "Connection", group: "Settings", sub: "Is live market data arriving on time?", icon: "monitor", allow: () => true },
  { id: "users", label: "Users", group: "Settings", sub: "Who can sign in, and what they can do", icon: "users", allow: r => r === "admin" },
  { id: "audit", label: "Activity log", group: "Settings", sub: "Who changed what, and when", icon: "audit", allow: r => r === "admin" },
  { id: "account", label: "My account", group: "Settings", sub: "Theme, password and sign-out", icon: "account", allow: () => true },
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
        <stop offset="0" stopColor="var(--text)" stopOpacity=".12" /><stop offset="1" stopColor="var(--text)" stopOpacity="0" /></linearGradient></defs>
      <path d={`${d} L100,70 L0,70 Z`} fill="url(#sg)" />
      <path d={d} fill="none" stroke="var(--text)" strokeWidth=".6" vectorEffect="non-scaling-stroke" />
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
        <h1>Trade the setup,<br /><span>not the noise.</span></h1>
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
            <MarketProblems />
            <DecisionPanel />
            <TradingPanel canOperate={canOperate} />
            <NiftyChart />
            <MarketDetails />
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
      {current !== "alerts" && <Toasts toasts={alerts.toasts} dismiss={alerts.dismiss} />}
    </div>
  );
}
