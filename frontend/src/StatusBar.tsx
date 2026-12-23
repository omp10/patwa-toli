import { useEffect, useState } from "react";
import { api } from "./api";
import { BAD, GOOD, MUTED, Pnl, SIGNAL, WARN, num } from "./ui";

type T = { ltp: number; prev_close?: number | null } | null | undefined;
type Overview = { nifty?: T; vix?: T; future?: T };
type Status = { worker_running: boolean; health: { broker: string; market_open: boolean; entries_blocked: boolean } | null };
type Dec = { condition: string; direction: string | null; timeframe: string; classification: string };
type St = { day_pnl?: number; open_positions: unknown[]; max_positions?: number; kill_switch: { active: boolean }; stale?: boolean };

function Item({ label, children, sub, color, title }: { label: string; children: React.ReactNode; sub?: React.ReactNode; color?: string; title?: string }) {
  return <div className="ticker-item" title={title}>
    <div className="ticker-label">{label}</div>
    <div className="ticker-value" style={{ color }}>{children}</div>
    {sub && <div className="ticker-sub">{sub}</div>}
  </div>;
}

/** The always-visible strip: market prices, the current signal and today's money. */
export function StatusBar() {
  const [ov, setOv] = useState<Overview>({});
  const [s, setS] = useState<Status | null>(null);
  const [d, setD] = useState<Dec | null>(null);
  const [t, setT] = useState<St | null>(null);
  useEffect(() => {
    const load = () => {
      api<Overview>("/api/market/overview").then(setOv).catch(() => {});
      api<Status>("/api/market/status").then(setS).catch(() => {});
      api<Dec>("/api/decision/latest").then(setD).catch(() => {});
      api<St>("/api/trading/state").then(setT).catch(() => {});
    };
    load();
    const id = setInterval(load, 3000);
    return () => clearInterval(id);
  }, []);
  const q = (x: T) => {
    const chg = x?.prev_close ? (x.ltp / x.prev_close - 1) * 100 : null;
    return chg == null ? null : <span style={{ color: chg >= 0 ? GOOD : BAD }}>{chg >= 0 ? "▲" : "▼"} {Math.abs(chg).toFixed(2)}%</span>;
  };
  const h = s?.health;
  const market = !s?.worker_running ? ["NO DATA", BAD] : h?.entries_blocked ? ["DATA PROBLEM", BAD]
    : h?.market_open ? ["OPEN", GOOD] : ["CLOSED", MUTED];
  const sig = d ? SIGNAL[d.condition] : undefined;
  const vix = ov.vix?.ltp;
  return (
    <div className="ticker">
      {t?.kill_switch.active && <Item label="Trading" color={BAD}>STOPPED</Item>}
      <Item label="Today's P&L" sub={t ? `${t.open_positions.length}${t.max_positions ? ` of ${t.max_positions}` : ""} trades open` : null}><Pnl v={t?.day_pnl} /></Item>
      <Item label="Signal" color={sig?.tone ? `var(--${sig.tone})` : undefined}>{sig?.text ?? "—"}</Item>
      <Item label="Market" color={market[1]} sub={h?.broker === "mock" ? <span style={{ color: WARN }}>practice data</span> : null}>{market[0]}</Item>
      <Item label="NIFTY" sub={q(ov.nifty)}>{num(ov.nifty?.ltp)}</Item>
      <Item label="NIFTY future" title="Near-month future contract" sub={q(ov.future)}>{num(ov.future?.ltp)}</Item>
      <Item label="India VIX" title="Fear gauge: above 25 is very nervous" color={vix != null && vix >= 25 ? WARN : undefined}
        sub={vix == null ? null : vix >= 25 ? "very nervous" : vix >= 18 ? "nervous" : "calm"}>{num(vix)}</Item>
    </div>
  );
}
