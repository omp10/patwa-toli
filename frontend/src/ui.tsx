import type { CSSProperties, ReactNode } from "react";

// Theme colours (CSS variables from styles.css) for inline styles.
export const GOOD = "var(--good)", BAD = "var(--bad)", WARN = "var(--warn)", MUTED = "var(--text-muted)",
  ACCENT = "var(--accent-2)";

export const card: CSSProperties = { background: "var(--surface)", border: "1px solid var(--border)",
  borderRadius: "var(--radius)", padding: 18, marginBottom: 16, boxShadow: "var(--shadow)" };
export const table: CSSProperties = { width: "100%", fontSize: 13, borderCollapse: "collapse" };
export const th: CSSProperties = { textAlign: "left" };
export const td: CSSProperties = {};
export const btn: CSSProperties = {};
export const input: CSSProperties = {};

export const ist = (iso?: string | null) => iso ? new Date(iso).toLocaleTimeString("en-IN", { timeZone: "Asia/Kolkata" }) : "—";
export const istDT = (iso?: string | null) => iso ? new Date(iso).toLocaleString("en-IN", { timeZone: "Asia/Kolkata",
  day: "2-digit", month: "short", hour: "2-digit", minute: "2-digit" }) : "—";
export const num = (v?: number | null, d = 2) => v == null ? "—" : v.toLocaleString("en-IN", { maximumFractionDigits: d });
export const inr = (v?: number | null) => num(v, 0);
export const mins = (a: string, b?: string | null) => {
  const m = Math.round(((b ? Date.parse(b) : Date.now()) - Date.parse(a)) / 60000);
  return m < 60 ? `${m}m` : `${Math.floor(m / 60)}h ${m % 60}m`;
};

export function Pnl({ v }: { v?: number | null }) {
  if (v == null) return <span className="muted">—</span>;
  return <span style={{ color: v > 0 ? GOOD : v < 0 ? BAD : undefined, fontWeight: 600, whiteSpace: "nowrap" }}>
    {v > 0 ? "+" : v < 0 ? "−" : ""}₹{inr(Math.abs(v))}</span>;
}

export function Stat({ label, children, hint }: { label: string; children: ReactNode; hint?: string }) {
  return (
    <div className="stat" title={hint}>
      <div className="stat-label">{label}</div>
      <div className="stat-value">{children}</div>
    </div>
  );
}

export function Pill({ tone, children, dot, live }: { tone?: "good" | "bad" | "warn" | "accent"; children: ReactNode;
  dot?: boolean; live?: boolean }) {
  return <span className={`pill${tone ? ` pill-${tone}` : ""}`}>
    {dot && <span className={`dot${live ? " live-dot" : ""}`} />}{children}</span>;
}

export function Card({ title, right, children, style }: { title?: ReactNode; right?: ReactNode; children: ReactNode;
  style?: CSSProperties }) {
  return (
    <section className="card" style={style}>
      {(title || right) && <div className="card-head"><div className="card-title">{title}</div>
        {right && <div style={{ marginLeft: "auto", display: "flex", gap: 8, alignItems: "center" }}>{right}</div>}</div>}
      {children}
    </section>
  );
}

/** Collapsed by default: keeps expert-level detail one click away instead of on the page. */
export function Details({ title, hint, children, open }: { title: ReactNode; hint?: ReactNode; children: ReactNode; open?: boolean }) {
  return (
    <details className="more" open={open}>
      <summary><span className="more-caret" />{title}{hint && <span className="more-hint">{hint}</span>}</summary>
      <div className="more-body">{children}</div>
    </details>
  );
}

/** A row of mutually exclusive choices (filters, timeframes). */
export function Tabs<T extends string>({ value, options, onChange }: { value: T; options: [T, string][]; onChange: (v: T) => void }) {
  return <div className="tabs" role="tablist">
    {options.map(([v, label]) => <button key={v} role="tab" aria-selected={v === value} className={v === value ? "on" : ""}
      onClick={() => onChange(v)}>{label}</button>)}
  </div>;
}

/** One coloured line that says what is wrong (or right) in plain words. */
export function Banner({ tone, children }: { tone: "good" | "bad" | "warn" | "info"; children: ReactNode }) {
  return <div className={`banner banner-${tone}`}>{children}</div>;
}

/** Big number tiles used at the top of pages. */
export function Kpis({ children }: { children: ReactNode }) {
  return <div className="kpis">{children}</div>;
}
export function Kpi({ label, children, sub, tone }: { label: string; children: ReactNode; sub?: ReactNode; tone?: "good" | "bad" | "warn" }) {
  return <div className="kpi">
    <div className="kpi-label">{label}</div>
    <div className="kpi-value" style={{ color: tone ? `var(--${tone})` : undefined }}>{children}</div>
    {sub && <div className="kpi-sub">{sub}</div>}
  </div>;
}

/** Filled bar: how much of a limit is used. */
export function Meter({ used, max, tone }: { used: number; max: number; tone?: "good" | "bad" | "warn" }) {
  const pct = max > 0 ? Math.min(100, Math.max(0, (used / max) * 100)) : 0;
  const t = tone ?? (pct >= 80 ? "bad" : pct >= 50 ? "warn" : "good");
  return <div className="meter"><div style={{ width: `${pct}%`, background: `var(--${t})` }} /></div>;
}

// ---- plain-language labels for engine codes ----
export const SIGNAL: Record<string, { text: string; tone: "good" | "bad" | "warn" | undefined; help: string }> = {
  BULLISH: { text: "Market looks UP", tone: "good", help: "Conditions favour buying a CALL." },
  BEARISH: { text: "Market looks DOWN", tone: "bad", help: "Conditions favour buying a PUT." },
  NEUTRAL: { text: "No clear direction", tone: "warn", help: "Waiting for more confirmation." },
  NO_TRADE: { text: "Stay out", tone: undefined, help: "Conditions are not suitable for any trade." },
};
export const SETUP: Record<string, string> = { A_PLUS: "A+ setup", QUALIFIED: "Good setup", WATCH: "Watch only", NO_TRADE: "No setup" };
export const EXIT: Record<string, string> = {
  stop_loss: "Stop-loss hit", breakeven_stop: "Stopped at cost", trailing_stop: "Trailing stop hit",
  target1: "Target 1 hit", target1_partial: "Target 1 hit", target2: "Target 2 hit", time_exit: "Held too long", session_end: "Market closing",
  market_condition: "Market turned unsafe", opposite_signal: "Signal reversed", technical_reversal: "Chart reversed",
  kill_switch: "Kill switch", manual: "Closed by hand",
};
export const RULE: Record<string, string> = {
  kill_switch: "Kill switch", market_data: "Bad market data", daily_loss_limit: "Daily loss limit reached",
  entry_window: "Outside trading hours", max_positions: "Too many open trades", duplicate_contract: "Already holding this option",
  duplicate_direction: "Already holding this direction", averaging_down: "No adding to a losing trade",
  loss_cooldown: "Pause after losses", capital: "Not enough capital",
};
export const plain = (map: Record<string, string>, code?: string | null) =>
  code ? map[code] ?? code.replace(/_/g, " ").replace(/^\w/, c => c.toUpperCase()) : "—";
/** "NIFTY22DEC2626200CE" -> name "NIFTY 26200 CALL", expiry "22 Dec". Unknown formats are shown as they are. */
export function option(symbol?: string | null): { name: string; expiry: string } {
  const m = /^([A-Z]+?)(\d{2})([A-Z]{3})\d{2}(\d+)(CE|PE)$/.exec(symbol ?? "");
  return m ? { name: `${m[1]} ${m[4]} ${m[5] === "CE" ? "CALL" : "PUT"}`, expiry: `${m[2]} ${m[3][0]}${m[3].slice(1).toLowerCase()}` }
    : { name: symbol ?? "—", expiry: "" };
}
/** Engine messages (alerts) in plain words: option names, rule codes, conditions and scores. */
export const plainText = (msg: string) => msg
  .replace(/\b[A-Z]+\d{2}[A-Z]{3}\d{7,}(CE|PE)\b/g, s => option(s).name)
  .replace(/\bbull (\d+) \/ bear (\d+)/g, "up score $1, down score $2")
  .replace(/\b(BULLISH|BEARISH|NEUTRAL|NO_TRADE)\b/g, s => SIGNAL[s].text.toLowerCase())
  .replace(/\b(A_PLUS|QUALIFIED|WATCH)\b/g, s => SETUP[s])
  .replace(/\b[a-z]+\d*_[a-z_]+\b/g, s => plain({ ...RULE, ...EXIT }, s).toLowerCase())
  .replace(/^daily loss limit: day P&L -([\d.]+) <= -([\d.]+)/, (_, a, b) => `Daily loss limit reached: lost ${rupees(a)}, limit ${rupees(b)}`)
  .replace(/\bBUY (?:CALL|PUT) (?=NIFTY \d+ (?:CALL|PUT))/g, "buy ")
  .replace(/\b(?:Qualified|(A\+)) (bullish|bearish) setup/g, (_, a, d) => `${a ?? "Good"} setup to buy a ${d === "bullish" ? "CALL" : "PUT"}`)
  .replace(/\b(bullish|bearish) (?:score )?([\d.]+) vs ([\d.]+)/g, (_, d, a, b) => `${d === "bullish" ? "up" : "down"} score ${Math.round(+a)} against ${Math.round(+b)}`)
  .replace(/\b(bullish|bearish) score ([\d.]+) below (\d+)/g, (_, d, a, b) => `${d === "bullish" ? "up" : "down"} score ${a} is too low, needs ${b}`)
  .replace(/P&L ([+-])([\d.]+)/g, (_, s, n) => `${s === "+" ? "profit" : "loss"} ${rupees(n)}`)
  .replace(/ @ ([\d.]+)/g, " at ₹$1")
  .replace(/^Market condition /, "")
  .replace(/ -> /g, " → ")
  .replace(/^[a-z]/, c => c.toUpperCase());
const rupees = (n: string) => "₹" + Math.round(+n).toLocaleString("en-IN");
export const BROKER: Record<string, string> = { angelone: "Angel One", mock: "Practice data" };
export const side = (d?: string | null) => d === "CE" || d === "CALL" ? "CALL" : d === "PE" || d === "PUT" ? "PUT" : d ?? "—";

// ---- icons (stroke icons, inherit currentColor) ----
const P = { fill: "none", stroke: "currentColor", strokeWidth: 1.8, strokeLinecap: "round" as const, strokeLinejoin: "round" as const };
const svg = (d: ReactNode) => <svg viewBox="0 0 24 24" {...P}>{d}</svg>;
export const Icon = {
  dashboard: svg(<><rect x="3" y="3" width="7" height="9" rx="1.5" /><rect x="14" y="3" width="7" height="5" rx="1.5" />
    <rect x="14" y="12" width="7" height="9" rx="1.5" /><rect x="3" y="16" width="7" height="5" rx="1.5" /></>),
  trades: svg(<><path d="M7 4v16M7 4 3.5 7.5M7 4l3.5 3.5" /><path d="M17 20V4m0 16-3.5-3.5M17 20l3.5-3.5" /></>),
  performance: svg(<><path d="M3 20h18" /><path d="m4 15 5-5 4 4 7-8" /><path d="M15 6h5v5" /></>),
  backtest: svg(<><circle cx="12" cy="12" r="8.5" /><path d="M12 7.5V12l3 2" /><path d="M3.5 12H2m20 0h-1.5" /></>),
  reports: svg(<><path d="M14 3H7a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V8z" /><path d="M14 3v5h5M9 13h6M9 17h6M9 9h2" /></>),
  alerts: svg(<><path d="M6 8a6 6 0 1 1 12 0c0 7 3 8 3 8H3s3-1 3-8" /><path d="M10.3 21a1.94 1.94 0 0 0 3.4 0" /></>),
  config: svg(<><path d="M4 6h10M18 6h2M4 12h4M12 12h8M4 18h12M20 18h0" /><circle cx="16" cy="6" r="2" />
    <circle cx="10" cy="12" r="2" /><circle cx="18" cy="18" r="2" /></>),
  users: svg(<><circle cx="9" cy="8" r="3.5" /><path d="M2.5 20c.8-3.5 3.4-5.5 6.5-5.5s5.7 2 6.5 5.5" />
    <path d="M16 4.6a3.5 3.5 0 0 1 0 6.8M18.5 14.8c1.6.8 2.7 2.5 3 5.2" /></>),
  audit: svg(<><path d="M12 3 4 6v6c0 4.5 3.4 8.3 8 9 4.6-.7 8-4.5 8-9V6z" /><path d="m8.5 12 2.5 2.5 4.5-5" /></>),
  monitor: svg(<path d="M3 12h4l2.5-6 4 12 2.5-6H21" />),
  account: svg(<><circle cx="12" cy="8" r="4" /><path d="M4 21c1-4 4.3-6 8-6s7 2 8 6" /></>),
  logout: svg(<><path d="M15 4h3a2 2 0 0 1 2 2v12a2 2 0 0 1-2 2h-3" /><path d="M10 17l-5-5 5-5M5 12h11" /></>),
  check: svg(<path d="m5 12.5 4.5 4.5L19 7" />),
  shield: svg(<><path d="M12 3 4 6v6c0 4.5 3.4 8.3 8 9 4.6-.7 8-4.5 8-9V6z" /></>),
  bolt: svg(<path d="M13 2 4 14h7l-1 8 9-12h-7z" />),
  chart: svg(<><path d="M3 3v18h18" /><path d="M7 15l3-4 3 2 5-7" /></>),
};
