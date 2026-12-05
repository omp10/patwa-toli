import { useEffect, useState } from "react";
import { api } from "./api";
import { BAD, GOOD, MUTED, Pnl, WARN, num } from "./ui";

type T = { ltp: number; prev_close?: number | null } | null | undefined;
type Overview = { nifty?: T; vix?: T; future?: T };
type Status = { worker_running: boolean; health: { broker: string; market_open: boolean; entries_blocked: boolean } | null };
type Dec = { condition: string; direction: string | null; timeframe: string; classification: string };
type St = { day_pnl?: number; open_positions: unknown[]; kill_switch: { active: boolean }; stale?: boolean };

const COND: Record<string, string> = { BULLISH: GOOD, BEARISH: BAD, NEUTRAL: WARN, NO_TRADE: MUTED };

function Item({ label, children, color }: { label: string; children: React.ReactNode; color?: string }) {
  return <div style={{ padding: "0 12px", borderRight: "1px solid #2a2f3a" }}>
    <div style={{ fontSize: 11, opacity: 0.55 }}>{label}</div>
    <div style={{ fontWeight: 600, color }}>{children}</div>
  </div>;
}

/** SOW 11.1: the always-visible strip. */
export function StatusBar() {
  const [ov, setOv] = useState<Overview>({});
  const [s, setS] = useState<Status | null>(null);
  const [d, setD] = useState<Dec | null>(null);
  const [t, setT] = useState<St | null>(null);
  const [ver, setVer] = useState("");
  useEffect(() => {
    api<{ version: string }>("/api/config/strategy").then(c => setVer(c.version)).catch(() => {});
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
    return <>{num(x?.ltp)} {chg != null && <span style={{ fontSize: 12, color: chg >= 0 ? GOOD : BAD }}>
      {chg >= 0 ? "▲" : "▼"}{Math.abs(chg).toFixed(2)}%</span>}</>;
  };
  const h = s?.health;
  const data = !s?.worker_running ? ["DOWN", BAD] : h?.entries_blocked ? ["DEGRADED", BAD] : ["OK", GOOD];
  return (
    <div style={{ display: "flex", flexWrap: "wrap", rowGap: 8, background: "#12151b", borderRadius: 8,
      padding: "8px 0", marginBottom: 16, fontSize: 14 }}>
      <Item label="NIFTY">{q(ov.nifty)}</Item>
      <Item label="NIFTY FUT">{q(ov.future)}{ov.future && ov.nifty &&
        <span style={{ fontSize: 11, opacity: 0.6 }}> ({(ov.future.ltp - ov.nifty.ltp) >= 0 ? "+" : ""}{num(ov.future.ltp - ov.nifty.ltp, 1)})</span>}</Item>
      <Item label="INDIA VIX">{q(ov.vix)}</Item>
      <Item label="Direction" color={d ? COND[d.condition] : undefined}>{d ? d.condition.replace("_", " ") : "—"}</Item>
      <Item label="Timeframe">{d?.timeframe ?? "—"}</Item>
      <Item label="Session" color={h?.market_open ? GOOD : MUTED}>{h ? (h.market_open ? "OPEN" : "CLOSED") : "—"}</Item>
      <Item label={`Data${h ? ` · ${h.broker}` : ""}`} color={data[1]}>{data[0]}</Item>
      <Item label="Strategy">{ver || "—"}</Item>
      <Item label="Mode" color={WARN}>PAPER</Item>
      <Item label="Day P&L"><Pnl v={t?.day_pnl} /></Item>
      <Item label="Open positions">{t ? t.open_positions.length : "—"}</Item>
      {t?.kill_switch.active && <Item label="Kill switch" color={BAD}>ON</Item>}
    </div>
  );
}
