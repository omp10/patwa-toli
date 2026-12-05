import { useEffect, useState } from "react";
import { api } from "./api";
import { REPLAY_KEY } from "./Reports";

type ParamScore = { parameter: string; weight: number; available: boolean; bullish_points: number; bearish_points: number };
type Decision = {
  ts: string; timeframe: string; trigger: string; condition: string; direction: string | null; classification: string;
  bullish_score: number; bearish_score: number; score_difference: number; conflict_penalty: number;
  supporting: string[]; conflicting: string[]; missing: string[]; required_confirmations: string[];
  contract: { moneyness: string; quote: { symbol: string } } | null; contract_score: number | null;
  entry_permitted: boolean; reasons: string[]; flags: string[]; params: ParamScore[];
};
type Row = { id: string; ts: string; condition: string; classification: string; bullish_score: number;
  bearish_score: number; contract: string | null; entry_permitted: boolean; reasons: string[] };
type Thresholds = { a_plus: number; qualified: number; watch: number; min_score_difference: number };

const card = { background: "#171a21", borderRadius: 8, padding: 16, marginBottom: 16 } as const;
const COND: Record<string, string> = { BULLISH: "#4ade80", BEARISH: "#f87171", NEUTRAL: "#fbbf24", NO_TRADE: "#888" };
const CLS: Record<string, string> = { A_PLUS: "A+", QUALIFIED: "Qualified", WATCH: "Watch", NO_TRADE: "No trade" };
const ist = (iso: string) => new Date(iso).toLocaleTimeString("en-IN", { timeZone: "Asia/Kolkata" });

function ScoreBar({ label, v, color, t }: { label: string; v: number; color: string; t: Thresholds | null }) {
  return (
    <div style={{ marginBottom: 8 }}>
      <div style={{ fontSize: 12, opacity: 0.7 }}>{label} <b style={{ color, fontSize: 18 }}>{v.toFixed(1)}</b></div>
      <div style={{ position: "relative", background: "#262a33", height: 12, borderRadius: 6 }}>
        <div style={{ background: color, height: 12, borderRadius: 6, width: `${Math.min(v, 100)}%` }} />
        {t && [t.watch, t.qualified, t.a_plus].map(x => (
          <div key={x} title={`${x}`} style={{ position: "absolute", left: `${x}%`, top: -2, bottom: -2, width: 1, background: "#ddd", opacity: 0.6 }} />
        ))}
      </div>
    </div>
  );
}

export function DecisionPanel() {
  const [d, setD] = useState<Decision | null>(null);
  const [hist, setHist] = useState<Row[]>([]);
  const [t, setT] = useState<Thresholds | null>(null);
  useEffect(() => {
    api<{ thresholds: Thresholds }>("/api/config/strategy").then(c => setT(c.thresholds)).catch(() => {});
    const load = () => {
      api<Decision>("/api/decision/latest").then(setD).catch(() => {});
      api<Row[]>("/api/decision/history?limit=15").then(setHist).catch(() => {});
    };
    load();
    const id = setInterval(load, 5000);
    return () => clearInterval(id);
  }, []);
  if (!d) return <div style={card}>Decision engine: waiting…</div>;
  const provisional = !d.trigger.startsWith("close_");
  return (
    <>
      <div style={{ ...card, borderLeft: `6px solid ${COND[d.condition]}` }}>
        <div style={{ display: "flex", gap: 24, flexWrap: "wrap" }}>
          <div style={{ minWidth: 220 }}>
            <div style={{ fontSize: 12, opacity: 0.6 }}>Decision · {d.timeframe} · {ist(d.ts)} {provisional && "· provisional"}</div>
            <div style={{ fontSize: 28, fontWeight: 700, color: COND[d.condition] }}>
              {d.condition.replace("_", " ")}{d.direction ? ` → BUY ${d.direction}` : ""}
            </div>
            <div style={{ fontSize: 14 }}>{CLS[d.classification]}</div>
            <div style={{ marginTop: 8, fontSize: 14, fontWeight: 600, color: d.entry_permitted ? "#4ade80" : "#aaa" }}>
              {d.entry_permitted ? "✓ Paper entry permitted" : "Entry not permitted"}
            </div>
            {d.contract && <div style={{ fontSize: 12 }}>{d.contract.moneyness} {d.contract.quote.symbol} · suitability {d.contract_score?.toFixed(0)}</div>}
          </div>
          <div style={{ flex: 1, minWidth: 280 }}>
            <ScoreBar label="Bullish" v={d.bullish_score} color="#4ade80" t={t} />
            <ScoreBar label="Bearish" v={d.bearish_score} color="#f87171" t={t} />
            <div style={{ fontSize: 12, opacity: 0.7 }}>
              gap {d.score_difference.toFixed(1)}{t ? ` (min ${t.min_score_difference})` : ""}
              {d.conflict_penalty > 0 && ` · conflict penalty −${d.conflict_penalty.toFixed(1)}`}
            </div>
          </div>
        </div>
        <div style={{ fontSize: 13, marginTop: 10 }}>
          {d.reasons.map(r => <div key={r}>• {r}</div>)}
          {d.required_confirmations.length > 0 && (
            <div style={{ marginTop: 6, color: "#fbbf24" }}>Waiting for: {d.required_confirmations.join(" · ")}</div>
          )}
          <div style={{ marginTop: 6, fontSize: 12, opacity: 0.75 }}>
            Supporting: {d.supporting.join(", ") || "–"} · Conflicting: {d.conflicting.join(", ") || "–"}
            {d.missing.length > 0 && ` · Missing: ${d.missing.join(", ")}`}
          </div>
        </div>
        <table style={{ fontSize: 12, marginTop: 10, width: "100%", textAlign: "right" }}>
          <thead style={{ opacity: 0.6 }}><tr><th style={{ textAlign: "left" }}>Parameter</th><th>Weight</th><th>Bullish pts</th><th>Bearish pts</th></tr></thead>
          <tbody>
            {d.params.map(p => (
              <tr key={p.parameter} style={{ opacity: p.available ? 1 : 0.45 }}>
                <td style={{ textAlign: "left" }}>{p.parameter}</td><td>{p.weight.toFixed(0)}</td>
                <td style={{ color: "#4ade80" }}>{p.bullish_points.toFixed(1)}</td><td style={{ color: "#f87171" }}>{p.bearish_points.toFixed(1)}</td>
              </tr>
            ))}
          </tbody>
        </table>
        <div style={{ fontSize: 11, opacity: 0.5, marginTop: 6 }}>
          A+ is a strategy-defined quality band, not a probability of profit. Risk checks (Phase 6) can still veto any entry.
        </div>
      </div>
      <div style={card}>
        <b>Confirmed decisions</b> <span style={{ fontSize: 12, opacity: 0.6 }}>(candle closes)</span>
        <table style={{ width: "100%", fontSize: 12, marginTop: 8 }}>
          <thead style={{ opacity: 0.6 }}><tr><th>Time</th><th>Condition</th><th>Band</th><th>Bull</th><th>Bear</th><th>Contract</th><th>Entry</th><th style={{ textAlign: "left" }}>Reason</th><th /></tr></thead>
          <tbody>
            {hist.map(h => (
              <tr key={h.id} style={{ textAlign: "center" }}>
                <td>{ist(h.ts)}</td><td style={{ color: COND[h.condition] }}>{h.condition}</td><td>{CLS[h.classification]}</td>
                <td>{h.bullish_score.toFixed(0)}</td><td>{h.bearish_score.toFixed(0)}</td><td>{h.contract ?? "–"}</td>
                <td>{h.entry_permitted ? "✓" : ""}</td><td style={{ textAlign: "left", opacity: 0.75 }}>{h.reasons[0]}</td>
                <td><button title="Replay this decision" style={{ fontSize: 11, cursor: "pointer" }}
                  onClick={() => { sessionStorage.setItem(REPLAY_KEY, h.id); location.hash = "reports"; }}>replay</button></td>
              </tr>
            ))}
          </tbody>
        </table>
        {!hist.length && <div style={{ opacity: 0.6, fontSize: 12 }}>None yet: the first appears when a {d.timeframe} candle closes.</div>}
      </div>
    </>
  );
}
