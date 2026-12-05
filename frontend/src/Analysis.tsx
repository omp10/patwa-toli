import { Fragment, useEffect, useState } from "react";
import { api } from "./api";

type Evidence = { name: string; signal: number; weight: number; detail: string };
type Reading = { parameter: string; available: boolean; bullish: number; bearish: number;
  evidence: Evidence[]; flags: string[]; reason: string | null };
type Check = { score: number; passed: boolean; detail: string };
type Candidate = { moneyness: string; suitability: number; passed: boolean; premium: number | null;
  lots_by_budget: number; failed: string[]; checks: Record<string, Check>;
  quote: { symbol: string; strike: number; side: string } };
type Selection = { side: string; reason: string; chosen: Candidate | null; atm: Candidate | null };
type Result = { ts: string; timeframe: string; trigger: string; flags: string[];
  readings: Record<string, Reading>; selections: Record<string, Selection> };

const card = { background: "#171a21", borderRadius: 8, padding: 16, marginBottom: 16 } as const;
const LABELS: Record<string, string> = {
  open_interest: "Open Interest", heavyweights: "Heavyweights", india_vix: "India VIX", delta: "Delta",
  gamma: "Gamma", theta: "Theta", vega: "Vega", atm_itm: "ATM / ITM", eps: "EPS (entry)",
};

function Bar({ v, color }: { v: number; color: string }) {
  return (
    <div style={{ background: "#262a33", height: 8, borderRadius: 4, width: 120, display: "inline-block" }}>
      <div style={{ background: color, height: 8, borderRadius: 4, width: `${Math.round(v * 100)}%` }} />
    </div>
  );
}

function ContractCard({ s }: { s: Selection }) {
  const c = s.chosen ?? s.atm;
  return (
    <div style={{ flex: 1, minWidth: 320 }}>
      <b>{s.side === "CE" ? "BUY CALL" : "BUY PUT"}</b>{" "}
      {s.chosen ? <span style={{ color: "#4ade80" }}>{s.chosen.moneyness} {s.chosen.quote.symbol}</span>
        : <span style={{ color: "#f87171" }}>no eligible contract</span>}
      <div style={{ fontSize: 12, opacity: 0.7 }}>{s.reason}</div>
      {c && (
        <>
          <div style={{ fontSize: 12, margin: "6px 0" }}>
            Suitability <b>{c.suitability.toFixed(0)}</b>/100 · premium {c.premium?.toFixed(2) ?? "–"} ·{" "}
            {c.lots_by_budget} lot(s) within risk budget
          </div>
          <table style={{ fontSize: 12, width: "100%" }}>
            <tbody>
              {Object.entries(c.checks).map(([k, ch]) => (
                <tr key={k}>
                  <td style={{ color: ch.passed ? "#4ade80" : "#f87171", width: 16 }}>{ch.passed ? "✓" : "✗"}</td>
                  <td style={{ width: 70 }}>{k}</td>
                  <td style={{ width: 40, opacity: 0.7 }}>{Math.round(ch.score * 100)}</td>
                  <td style={{ opacity: 0.7 }}>{ch.detail}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </>
      )}
    </div>
  );
}

export function AnalysisPanel() {
  const [r, setR] = useState<Result | null>(null);
  const [open, setOpen] = useState<string | null>(null);
  useEffect(() => {
    const load = () => api<Result>("/api/analysis/latest").then(setR).catch(() => {});
    load();
    const id = setInterval(load, 5000);
    return () => clearInterval(id);
  }, []);
  if (!r) return <div style={card}>Ten-parameter analysis: waiting for analysis worker…</div>;
  return (
    <>
      <div style={card}>
        <b>Ten-parameter analysis</b>{" "}
        <span style={{ fontSize: 12, opacity: 0.7 }}>
          {r.timeframe} · {r.trigger} · {new Date(r.ts).toLocaleTimeString("en-IN", { timeZone: "Asia/Kolkata" })}
        </span>
        {r.flags.map(f => (
          <div key={f} style={{ fontSize: 12, color: f.startsWith("NO_TRADE") ? "#f87171" : "#fbbf24" }}>{f}</div>
        ))}
        <table style={{ width: "100%", fontSize: 13, marginTop: 8 }}>
          <thead style={{ opacity: 0.6, fontSize: 12 }}>
            <tr><th style={{ textAlign: "left" }}>Parameter</th><th>Bullish</th><th>Bearish</th><th style={{ textAlign: "left" }}>Main reason</th></tr>
          </thead>
          <tbody>
            {Object.entries(r.readings).map(([k, x]) => (
              <Fragment key={k}>
                <tr onClick={() => setOpen(open === k ? null : k)} style={{ cursor: "pointer", opacity: x.available ? 1 : 0.5 }}>
                  <td>{LABELS[k] ?? k}</td>
                  <td><Bar v={x.bullish} color="#4ade80" /> {Math.round(x.bullish * 100)}</td>
                  <td><Bar v={x.bearish} color="#f87171" /> {Math.round(x.bearish * 100)}</td>
                  <td style={{ fontSize: 12, opacity: 0.8 }}>
                    {x.available ? (x.evidence[0]?.detail ?? "") : `unavailable: ${x.reason}`}
                  </td>
                </tr>
                {open === k && x.evidence.map((e, i) => (
                  <tr key={`${k}-${i}`} style={{ fontSize: 12, opacity: 0.75 }}>
                    <td style={{ paddingLeft: 16 }}>· {e.name}</td>
                    <td colSpan={2}>{e.signal > 0 ? "bullish" : e.signal < 0 ? "bearish" : "neutral"} (weight {e.weight})</td>
                    <td>{e.detail}</td>
                  </tr>
                ))}
              </Fragment>
            ))}
          </tbody>
        </table>
        <div style={{ fontSize: 11, opacity: 0.5, marginTop: 6 }}>
          Click a row for its evidence. Readings are inputs to the scoring engine (Phase 5), not trade signals.
        </div>
      </div>
      <div style={{ ...card, display: "flex", gap: 24, flexWrap: "wrap" }}>
        {r.selections.CE && <ContractCard s={r.selections.CE} />}
        {r.selections.PE && <ContractCard s={r.selections.PE} />}
      </div>
    </>
  );
}
