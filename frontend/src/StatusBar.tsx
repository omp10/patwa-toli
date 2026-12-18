import { useEffect, useState } from "react";
import { api } from "./api";
import { BAD, GOOD, MUTED, Pnl, SIGNAL, WARN, num } from "./ui";

type T = { ltp: number; prev_close?: number | null } | null | undefined;
type Overview = { nifty?: T; vix?: T; future?: T };
type Status = { worker_running: boolean; health: { broker: string; market_open: boolean; entries_blocked: boolean } | null };
type Dec = { condition: string; direction: string | null; timeframe: string; classification: string };
type St = { day_pnl?: number; open_positions: unknown[]; max_positions?: number; kill_switch: { active: boolean }; stale?: boolean };

function Item({ label, children, color, title }: { label: string; children: React.ReactNode; color?: string; title?: string }) {
  return <div className="ticker-item" title={title}>
    <div className="ticker-label">{label}</div>
    <div className="ticker-value" style={{ color }}>{children}</div>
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
    return <><span style={{ fontFamily: "var(--mono)" }}>{num(x?.ltp)}</span>{" "}{chg != null && <span style={{ fontSize: 12, color: chg >= 0 ? GOOD : BAD }}>
      {chg >= 0 ? "▲" : "▼"} {Math.abs(chg).toFixed(2)}%</span>}</>;
  };
  const h = s?.health;
  const market = !s?.worker_running ? ["NO DATA", BAD] : h?.entries_blocked ? ["DATA PROBLEM", BAD]
    : h?.market_open ? ["OPEN", GOOD] : ["CLOSED", MUTED];
  const sig = d ? SIGNAL[d.condition] : undefined;
  const vix = ov.vix?.ltp;
  return (
    <div className="ticker">
      <Item label="NIFTY">{q(ov.nifty)}</Item>
      <Item label="NIFTY future" title="Near-month future; the number in brackets is its premium over NIFTY">
        {q(ov.future)}{ov.future && ov.nifty &&
        <span style={{ fontSize: 11, opacity: 0.6 }}> ({(ov.future.ltp - ov.nifty.ltp) >= 0 ? "+" : ""}{num(ov.future.ltp - ov.nifty.ltp, 1)})</span>}</Item>
      <Item label="India VIX" title="Fear gauge: above 25 is very nervous" color={vix != null && vix >= 25 ? WARN : undefined}>{q(ov.vix)}</Item>
      <Item label="Signal" color={sig?.tone ? `var(--${sig.tone})` : undefined}>{sig?.text ?? "—"}</Item>
      <Item label="Market" color={market[1]}>{market[0]}{h?.broker === "mock" && <span style={{ fontSize: 11, color: WARN }}> (practice data)</span>}</Item>
      <Item label="Today's P&L"><Pnl v={t?.day_pnl} /></Item>
      <Item label="Open trades">{t ? `${t.open_positions.length}${t.max_positions ? ` / ${t.max_positions}` : ""}` : "—"}</Item>
      {t?.kill_switch.active && <Item label="Trading" color={BAD}>STOPPED</Item>}
    </div>
  );
}
