import { useEffect, useState } from "react";
import { api } from "./api";
import { REPLAY_KEY } from "./Reports";
import { plainText, Details, SETUP, SIGNAL, ist, plain, side, option } from "./ui";

type ParamScore = { parameter: string; weight: number; available: boolean; bullish_points: number; bearish_points: number };
type Decision = {
  ts: string; timeframe: string; trigger: string; condition: string; direction: string | null; classification: string;
  bullish_score: number; bearish_score: number; score_difference: number; conflict_penalty: number;
  supporting: string[]; conflicting: string[]; missing: string[]; required_confirmations: string[];
  contract: { moneyness: string; quote: { symbol: string } } | null; contract_score: number | null;
  entry_permitted: boolean; reasons: string[]; flags: string[]; params: ParamScore[];
  rule_mode?: string; rules?: { name: string; action: string; matched: boolean; checks: { ok: boolean | null }[] }[];
};
const RULE_ACTION: Record<string, string> = { BUY_CALL: "Buy CALL", BUY_PUT: "Buy PUT", BLOCK: "Block" };
type Row = { id: string; ts: string; condition: string; classification: string; bullish_score: number;
  bearish_score: number; contract: string | null; entry_permitted: boolean; reasons: string[] };
type Thresholds = { a_plus: number; qualified: number; watch: number; min_score_difference: number };

export const PARAM: Record<string, string> = {
  open_interest: "Open Interest", heavyweights: "Big NIFTY stocks", india_vix: "India VIX", delta: "Delta",
  gamma: "Gamma", theta: "Theta (time decay)", vega: "Vega (volatility)", atm_itm: "Option choice (ATM/ITM)", eps: "Chart entry signal",
};
const nice = (xs: string[]) => xs.map(x => PARAM[x] ?? x.replace(/_/g, " ")).join(", ");

function Score({ label, v, tone, t }: { label: string; v: number; tone: string; t: Thresholds | null }) {
  return (
    <div className="score">
      <div className="score-top"><span>{label}</span><b style={{ color: `var(--${tone})` }}>{v.toFixed(0)} / 100</b></div>
      <div className="score-bar">
        <div style={{ width: `${Math.min(v, 100)}%`, background: `var(--${tone})` }} />
        {t && [t.qualified, t.a_plus].map(x => <div key={x} className="score-mark" style={{ left: `${x}%` }} title={`${x}`} />)}
      </div>
    </div>
  );
}

/** Dashboard: what the system thinks right now, in one sentence, with the evidence folded away. */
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
  if (!d) return <div className="card empty">Waiting for the first signal…</div>;
  const sig = SIGNAL[d.condition] ?? { text: d.condition, tone: undefined, help: "" };
  const provisional = !d.trigger.startsWith("close_");
  const headline = d.entry_permitted && d.direction ? `BUY ${side(d.direction)}` : sig.text;
  const tone = d.entry_permitted && d.direction ? (side(d.direction) === "CALL" ? "good" : "bad") : sig.tone;
  return (
    <section className="card" style={{ borderLeft: `4px solid ${tone ? `var(--${tone})` : "var(--border-strong)"}` }}>
      <div className="section-head">
        <h2>Signal right now</h2>
        <span className="muted" style={{ fontSize: 12.5 }}>{d.timeframe} candle · {ist(d.ts)}{provisional ? " · candle still forming" : ""}</span>
      </div>
      <div className="signal">
        <div>
          <div className="signal-word" style={{ color: tone ? `var(--${tone})` : undefined }}>{headline}</div>
          <div className="signal-sub">{d.entry_permitted && d.contract
            ? <>Option: <b title={d.contract.quote.symbol}>{option(d.contract.quote.symbol).name}</b>{option(d.contract.quote.symbol).expiry && `, expires ${option(d.contract.quote.symbol).expiry}`}</>
            : sig.help}</div>
          <div className="signal-entry" style={{ color: d.entry_permitted ? "var(--good)" : "var(--text-muted)" }}>
            {d.entry_permitted ? "✓ A paper trade is allowed" : "✗ No trade now"} · {plain(SETUP, d.classification)}
          </div>
          {d.required_confirmations.length > 0 &&
            <div style={{ marginTop: 8, fontSize: 13, color: "var(--warn)" }}>Waiting for: {d.required_confirmations.join(", ")}</div>}
        </div>
        <div>
          <Score label="Up score (buy CALL)" v={d.bullish_score} tone="good" t={t} />
          <Score label="Down score (buy PUT)" v={d.bearish_score} tone="bad" t={t} />
          {d.rule_mode === "only" ? <div className="muted" style={{ fontSize: 12 }}>
            Your trading rules decide the direction; the scores are shown for information.</div>
            : t && <div className="muted" style={{ fontSize: 12 }}>
              A trade needs {t.qualified}+ (A+ at {t.a_plus}+) and a gap of {t.min_score_difference}+ between the two scores.
              {d.rule_mode === "confirm" && " A matching trading rule must agree."}</div>}
        </div>
      </div>
      {d.reasons.length > 0 && <ul className="why">{d.reasons.slice(0, 3).map(r => <li key={r}>{plainText(r)}</li>)}</ul>}

      {d.rules && d.rules.length > 0 && <Details title="Your trading rules"
        hint={`${d.rules.filter(r => r.matched).length} of ${d.rules.length} matched`}>
        <table><thead><tr><th>Rule</th><th>Action</th><th>Result</th><th className="num-r">Conditions true</th></tr></thead>
          <tbody>{d.rules.map(r => <tr key={r.name}><td>{r.name}</td><td>{RULE_ACTION[r.action] ?? r.action}</td>
            <td style={{ color: r.matched ? "var(--good)" : "var(--text-muted)" }}>{r.matched ? "✓ matched" : "not matched"}</td>
            <td className="num-r">{r.checks.filter(c => c.ok).length} / {r.checks.length}</td></tr>)}</tbody></table>
        <div className="muted" style={{ fontSize: 12, marginTop: 6 }}>Edit rules on the Configuration page, under Trading rules.</div>
      </Details>}

      <Details title="How this score was made" hint="points from each of the 10 checks">
        <div style={{ fontSize: 13, marginBottom: 8 }}>
          <div><span className="muted">Agree with the signal:</span> {nice(d.supporting) || "—"}</div>
          <div><span className="muted">Disagree:</span> {nice(d.conflicting) || "—"}
            {d.conflict_penalty > 0 && <span className="muted"> (score reduced by {d.conflict_penalty.toFixed(1)})</span>}</div>
          {d.missing.length > 0 && <div><span className="muted">No data:</span> {nice(d.missing)}</div>}
        </div>
        <table>
          <thead><tr><th>Check</th><th className="num-r">Max points</th><th className="num-r">Up points</th><th className="num-r">Down points</th></tr></thead>
          <tbody>{d.params.map(p => (
            <tr key={p.parameter} style={{ opacity: p.available ? 1 : 0.45 }}>
              <td>{PARAM[p.parameter] ?? p.parameter}{!p.available && " (no data)"}</td><td className="num-r">{p.weight.toFixed(0)}</td>
              <td className="num-r" style={{ color: "var(--good)" }}>{p.bullish_points.toFixed(1)}</td>
              <td className="num-r" style={{ color: "var(--bad)" }}>{p.bearish_points.toFixed(1)}</td>
            </tr>))}</tbody>
        </table>
        <div className="muted" style={{ fontSize: 12, marginTop: 6 }}>
          "A+" is a quality band set by the strategy, not a promise of profit. Safety rules can still block any trade.</div>
      </Details>

      <Details title="Recent signals" hint="one per closed candle">
        {!hist.length ? <div className="empty">None yet: the first appears when a {d.timeframe} candle closes.</div> : (
          <table>
            <thead><tr><th>Time</th><th>Signal</th><th>Setup</th><th className="num-r">Up</th><th className="num-r">Down</th>
              <th>Trade?</th><th>Main reason</th><th /></tr></thead>
            <tbody>{hist.map(h => (
              <tr key={h.id}>
                <td>{ist(h.ts)}</td>
                <td style={{ color: SIGNAL[h.condition]?.tone ? `var(--${SIGNAL[h.condition].tone})` : undefined }}>{SIGNAL[h.condition]?.text ?? h.condition}</td>
                <td>{plain(SETUP, h.classification)}</td>
                <td className="num-r">{h.bullish_score.toFixed(0)}</td><td className="num-r">{h.bearish_score.toFixed(0)}</td>
                <td>{h.entry_permitted ? `✓ ${h.contract ? option(h.contract).name : ""}` : "—"}</td>
                <td className="muted">{plainText(h.reasons[0] ?? "")}</td>
                <td><button className="btn-ghost" title="Re-run this signal from its saved data"
                  onClick={() => { sessionStorage.setItem(REPLAY_KEY, h.id); location.hash = "reports"; }}>Replay</button></td>
              </tr>))}</tbody>
          </table>)}
      </Details>
    </section>
  );
}
