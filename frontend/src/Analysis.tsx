import { Fragment, useEffect, useState } from "react";
import { api } from "./api";
import { PARAM } from "./Decision";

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

function Bar({ v, color }: { v: number; color: string }) {
  return (
    <div style={{ background: "var(--surface-3)", height: 8, borderRadius: 4, width: 90, display: "inline-block", verticalAlign: "middle", marginRight: 6 }}>
      <div style={{ background: color, height: 8, borderRadius: 4, width: `${Math.round(v * 100)}%` }} />
    </div>
  );
}

function ContractCard({ s }: { s: Selection }) {
  const c = s.chosen ?? s.atm;
  const [open, setOpen] = useState(false);
  return (
    <div style={{ flex: 1, minWidth: 300 }}>
      <b>If buying a {s.side === "CE" ? "CALL" : "PUT"}:</b>{" "}
      {s.chosen ? <span style={{ color: "var(--good)" }}>{s.chosen.quote.symbol} ({s.chosen.moneyness})</span>
        : <span style={{ color: "var(--bad)" }}>no suitable option</span>}
      <div className="muted" style={{ fontSize: 12.5 }}>{s.reason}</div>
      {c && <>
        <div style={{ fontSize: 13, margin: "6px 0" }}>
          Quality <b>{c.suitability.toFixed(0)}</b>/100 · price ₹{c.premium?.toFixed(2) ?? "–"} · up to {c.lots_by_budget} lot(s) within the risk budget
          {" "}<button className="btn-ghost" style={{ padding: "2px 6px" }} onClick={() => setOpen(!open)}>{open ? "hide checks" : "show checks"}</button>
        </div>
        {open && <table style={{ fontSize: 12.5 }}><tbody>
          {Object.entries(c.checks).map(([k, ch]) => (
            <tr key={k}>
              <td style={{ color: ch.passed ? "var(--good)" : "var(--bad)", width: 16 }}>{ch.passed ? "✓" : "✗"}</td>
              <td style={{ width: 80 }}>{k}</td><td className="muted">{ch.detail}</td>
            </tr>))}
        </tbody></table>}
      </>}
    </div>
  );
}

/** The ten checks behind the signal, and which option would be bought. Shown inside a collapsed section. */
export function AnalysisPanel() {
  const [r, setR] = useState<Result | null>(null);
  const [open, setOpen] = useState<string | null>(null);
  useEffect(() => {
    const load = () => api<Result>("/api/analysis/latest").then(setR).catch(() => {});
    load();
    const id = setInterval(load, 5000);
    return () => clearInterval(id);
  }, []);
  if (!r) return <div className="empty">Waiting for the analysis engine…</div>;
  return (
    <>
      {r.flags.map(f => (
        <div key={f} style={{ fontSize: 13, color: f.startsWith("NO_TRADE") ? "var(--bad)" : "var(--warn)" }}>⚠ {f.replace(/_/g, " ")}</div>
      ))}
      <table style={{ marginTop: 6 }}>
        <thead><tr><th>Check</th><th>Points to UP</th><th>Points to DOWN</th><th>What it sees</th></tr></thead>
        <tbody>
          {Object.entries(r.readings).map(([k, x]) => (
            <Fragment key={k}>
              <tr className="clickable" onClick={() => setOpen(open === k ? null : k)} style={{ opacity: x.available ? 1 : 0.5 }}>
                <td>{PARAM[k] ?? k} <span className="muted">{open === k ? "▾" : "▸"}</span></td>
                <td style={{ whiteSpace: "nowrap" }}><Bar v={x.bullish} color="var(--good)" />{Math.round(x.bullish * 100)}</td>
                <td style={{ whiteSpace: "nowrap" }}><Bar v={x.bearish} color="var(--bad)" />{Math.round(x.bearish * 100)}</td>
                <td className="muted" style={{ fontSize: 12.5 }}>{x.available ? (x.evidence[0]?.detail ?? "") : `No data: ${x.reason}`}</td>
              </tr>
              {open === k && x.evidence.map((e, i) => (
                <tr key={`${k}-${i}`} style={{ fontSize: 12.5 }}>
                  <td style={{ paddingLeft: 22 }} className="muted">{e.name}</td>
                  <td colSpan={2}>{e.signal > 0 ? "points UP" : e.signal < 0 ? "points DOWN" : "neutral"}</td>
                  <td className="muted">{e.detail}</td>
                </tr>))}
            </Fragment>
          ))}
        </tbody>
      </table>
      <div className="muted" style={{ fontSize: 12, margin: "6px 0 14px" }}>Click a check to see its evidence.</div>
      <div style={{ display: "flex", gap: 24, flexWrap: "wrap" }}>
        {r.selections.CE && <ContractCard s={r.selections.CE} />}
        {r.selections.PE && <ContractCard s={r.selections.PE} />}
      </div>
    </>
  );
}
