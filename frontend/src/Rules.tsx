import { useEffect, useMemo, useState } from "react";
import { api, send } from "./api";
import { BAD, Banner, GOOD, MUTED, Tabs, WARN, istDT, num } from "./ui";

type Kind = "number" | "yesno" | "choice" | "time";
type RField = { id: string; label: string; group: string; kind: Kind; unit: string; help: string; options: { value: string; label: string }[] };
type Cond = { field: string; op: string; value?: number | boolean | string | null; other?: string | null };
type Action = "BUY_CALL" | "BUY_PUT" | "BLOCK";
type Rule = { name: string; enabled: boolean; action: Action; match: "all" | "any"; conditions: Cond[] };
export type RulesCfg = { mode: "off" | "confirm" | "only"; rules: Rule[] };
type Check = { field: string; op: string; other: string | null; value: unknown; left: unknown; right: unknown; ok: boolean | null };
type RuleResult = { name: string; action: Action; match: string; matched: boolean; checks: Check[] };
type TestResult = { ts: string; condition: string; direction: string | null; entry_permitted: boolean;
  required_confirmations: string[]; reasons: string[]; rule_mode: string; rules: RuleResult[] };

const OP_WORDS: Record<string, string> = { ">": "is above", ">=": "is at least", "<": "is below", "<=": "is at most", "==": "is", "!=": "is not" };
const ACTIONS: [Action, string][] = [["BUY_CALL", "Buy CALL"], ["BUY_PUT", "Buy PUT"], ["BLOCK", "Block new trades"]];
const MODES: [RulesCfg["mode"], string][] = [["off", "Off"], ["confirm", "Score + rules agree"], ["only", "Rules only"]];
const MODE_HELP: Record<RulesCfg["mode"], string> = {
  off: "Rules are ignored. The 10-check score decides, as before. Block rules are ignored too.",
  confirm: "The score decides the direction, and a matching Buy rule for that direction must agree before a trade. With only Block rules, they just filter trades.",
  only: "Buy rules decide: a matching Buy CALL rule means up, Buy PUT means down. If both match, or none, there is no trade. Scores are still shown.",
};
const SAFETY = "In every mode a matching Block rule stops new trades, and the safety checks still apply: market data, VIX limits, a liquid option, candle close, and all risk limits.";

function defaultValue(f: RField): Cond["value"] {
  return f.kind === "number" ? 0 : f.kind === "yesno" ? true : f.kind === "choice" ? f.options[0]?.value ?? "" : "09:30";
}

export function RuleBuilder({ value, base, edit, draft, onChange, onReview }: {
  value: RulesCfg; base: RulesCfg | undefined; edit: boolean; draft: Record<string, unknown>;
  onChange: (v: RulesCfg) => void; onReview: () => void;
}) {
  const [fields, setFields] = useState<RField[]>([]);
  const [ops, setOps] = useState<Record<Kind, string[]>>({ number: [], yesno: [], choice: [], time: [] });
  const [test, setTest] = useState<TestResult | null>(null);
  const [err, setErr] = useState<string | null>(null);
  useEffect(() => {
    api<{ fields: RField[]; ops: Record<Kind, string[]> }>("/api/config/rule-fields")
      .then(r => { setFields(r.fields); setOps(r.ops); }).catch(e => setErr(String(e)));
  }, []);
  const byId = useMemo(() => Object.fromEntries(fields.map(f => [f.id, f])), [fields]);
  const groups = useMemo(() => [...new Set(fields.map(f => f.group))], [fields]);
  const numbers = fields.filter(f => f.kind === "number");
  const changed = JSON.stringify(value) !== JSON.stringify(base);

  const setRules = (rules: Rule[]) => { onChange({ ...value, rules }); setTest(null); };
  const setRule = (i: number, r: Partial<Rule>) => setRules(value.rules.map((x, j) => j === i ? { ...x, ...r } : x));
  const setCond = (i: number, k: number, c: Cond) =>
    setRule(i, { conditions: value.rules[i].conditions.map((x, j) => j === k ? c : x) });
  const newCond = (): Cond => ({ field: "nifty.close", op: ">", other: "nifty.ema_trend", value: null });
  const addRule = () => {
    let n = value.rules.length + 1;
    while (value.rules.some(r => r.name.toLowerCase() === `rule ${n}`)) n++;
    setRules([...value.rules, { name: `Rule ${n}`, enabled: true, action: "BUY_CALL", match: "all", conditions: [newCond()] }]);
  };
  const move = (i: number, d: number) => {
    const r = [...value.rules];
    [r[i], r[i + d]] = [r[i + d], r[i]];
    setRules(r);
  };
  const runTest = () => send<TestResult>("/api/config/rules/test", "POST", { config: draft, note: "test" })
    .then(r => { setTest(r); setErr(null); }).catch(e => { setTest(null); setErr(String(e)); });

  const fieldSelect = (cur: string, onPick: (id: string) => void, only?: RField[]) =>
    <select disabled={!edit} value={cur} onChange={e => onPick(e.target.value)}>
      {!byId[cur] && <option value={cur}>{cur}</option>}
      {groups.map(g => {
        const opts = (only ?? fields).filter(f => f.group === g);
        return opts.length ? <optgroup key={g} label={g}>{opts.map(f => <option key={f.id} value={f.id}>{f.label}</option>)}</optgroup> : null;
      })}
    </select>;

  const condRow = (i: number, k: number, c: Cond) => {
    const f = byId[c.field];
    const kind: Kind = f?.kind ?? "number";
    const pickField = (id: string) => {
      const nf = byId[id];
      if (nf) setCond(i, k, { field: id, op: ops[nf.kind][0] ?? "==", value: defaultValue(nf), other: null });
    };
    let compare = null, right;
    if (kind === "number") {
      const vsField = c.other != null;
      compare = <select disabled={!edit} value={vsField ? "field" : "value"} aria-label="Compare with"
        onChange={e => setCond(i, k, e.target.value === "field"
          ? { ...c, value: null, other: "nifty.ema_trend" } : { ...c, other: null, value: 0 })}>
        <option value="value">a number</option><option value="field">another value</option>
      </select>;
      right = vsField ? fieldSelect(c.other!, id => setCond(i, k, { ...c, other: id }), numbers)
        : <span className="rule-num"><input type="number" step="any" disabled={!edit} value={c.value as number ?? 0}
          onChange={e => e.target.value !== "" && setCond(i, k, { ...c, value: Number(e.target.value) })} />
          {f?.unit && <span className="muted">{f.unit}</span>}</span>;
    } else if (kind === "yesno") {
      right = <select disabled={!edit} value={String(c.value)} onChange={e => setCond(i, k, { ...c, value: e.target.value === "true" })}>
        <option value="true">Yes</option><option value="false">No</option></select>;
    } else if (kind === "choice") {
      right = <select disabled={!edit} value={String(c.value)} onChange={e => setCond(i, k, { ...c, value: e.target.value })}>
        {f?.options.map(o => <option key={o.value} value={o.value}>{o.label}</option>)}</select>;
    } else {
      right = <input type="time" disabled={!edit} value={String(c.value ?? "")}
        onChange={e => e.target.value && setCond(i, k, { ...c, value: e.target.value })} />;
    }
    return <div key={k} className="rule-cond">
      <span className="muted rule-join">{k === 0 ? "If" : value.rules[i].match === "all" ? "and" : "or"}</span>
      {fieldSelect(c.field, pickField)}
      <select disabled={!edit} value={c.op} aria-label="Comparison" onChange={e => setCond(i, k, { ...c, op: e.target.value })}>
        {(ops[kind] ?? []).map(o => <option key={o} value={o}>{OP_WORDS[o] ?? o}</option>)}</select>
      {compare ?? <span className="rule-gap" />}
      {right}
      {edit && value.rules[i].conditions.length > 1 ? <button className="btn-ghost" title="Remove this condition"
        onClick={() => setRule(i, { conditions: value.rules[i].conditions.filter((_, j) => j !== k) })}>✕</button> : <span />}
      {f?.help && <span className="muted rule-help">{f.help}</span>}
    </div>;
  };

  const shown = (v: unknown, field?: string) => {
    if (v === null || v === undefined) return <span style={{ color: WARN }}>no data</span>;
    if (typeof v === "boolean") return v ? "yes" : "no";
    if (typeof v === "number") return num(v, 2) + (field && byId[field]?.unit && byId[field].unit !== "pts" ? ` ${byId[field].unit}` : "");
    const opt = field && byId[field]?.options.find(o => o.value === v);
    return opt ? opt.label : String(v);
  };

  return <section className="card">
    <div className="section-head">
      <h2>Trading rules</h2>
      <span className="muted" style={{ fontSize: 12.5 }}>{value.rules.length} rule{value.rules.length === 1 ? "" : "s"}
        {changed && <span style={{ color: WARN }}> · unsaved changes</span>}</span>
      <div className="right">
        <button disabled={value.mode === "off" && !value.rules.length} onClick={runTest}
          title="Check the rules against the latest market reading. Nothing is saved.">Test against the market now</button>
        {edit && <button className="btn-primary" disabled={!changed} onClick={onReview}>Review and save</button>}
      </div>
    </div>
    <p className="help">Write your own conditions from the market values below. Rules are checked on every candle close, live and in backtests.</p>

    <div style={{ display: "flex", alignItems: "center", gap: 12, flexWrap: "wrap", marginBottom: 6 }}>
      <b style={{ fontSize: 13 }}>How rules are used</b>
      {edit ? <Tabs value={value.mode} options={MODES} onChange={m => { onChange({ ...value, mode: m }); setTest(null); }} />
        : <span>{MODES.find(m => m[0] === value.mode)?.[1]}</span>}
    </div>
    <div className="muted" style={{ fontSize: 12.5, marginBottom: 4 }}>{MODE_HELP[value.mode]}</div>
    <div className="muted" style={{ fontSize: 12, marginBottom: 14 }}>{SAFETY}</div>

    {err && <Banner tone="bad">{err}</Banner>}
    {!value.rules.length && <div className="empty" style={{ padding: "18px 0" }}>No rules yet.{edit && " Add one to start."}</div>}

    {value.rules.map((r, i) => {
      const res = test?.rules.find(x => x.name === r.name);
      return <div key={i} className={`rule-card${r.enabled ? "" : " rule-off"}`}>
        <div className="rule-head">
          <input disabled={!edit} value={r.name} maxLength={80} style={{ fontWeight: 600, flex: "1 1 100px", minWidth: 100, maxWidth: 240 }}
            onChange={e => setRule(i, { name: e.target.value })} aria-label="Rule name" />
          <span className="muted">then</span>
          <select disabled={!edit} value={r.action} onChange={e => setRule(i, { action: e.target.value as Action })}
            className={`rule-action rule-${r.action.toLowerCase()}`}>
            {ACTIONS.map(([a, l]) => <option key={a} value={a}>{l}</option>)}</select>
          <span className="muted">when</span>
          <select disabled={!edit} value={r.match} onChange={e => setRule(i, { match: e.target.value as "all" | "any" })}>
            <option value="all">all are true</option><option value="any">any is true</option></select>
          {res && <span className={`pill pill-${res.matched ? "good" : "warn"}`}>{res.matched ? "matches now" : "does not match now"}</span>}
          <div className="right">
            <label style={{ display: "inline-flex", gap: 6, alignItems: "center", fontSize: 12.5 }}>
              <input type="checkbox" disabled={!edit} checked={r.enabled} onChange={e => setRule(i, { enabled: e.target.checked })} />On</label>
            {edit && <>
              <button className="btn-ghost" disabled={i === 0} onClick={() => move(i, -1)} title="Move up">↑</button>
              <button className="btn-ghost" disabled={i === value.rules.length - 1} onClick={() => move(i, 1)} title="Move down">↓</button>
              <button className="btn-danger" onClick={() => confirm(`Delete the rule "${r.name}"?`) && setRules(value.rules.filter((_, j) => j !== i))}>Delete</button>
            </>}
          </div>
        </div>
        {r.conditions.map((c, k) => condRow(i, k, c))}
        {edit && r.conditions.length < 20 && <button className="btn-ghost" style={{ marginTop: 4 }}
          onClick={() => setRule(i, { conditions: [...r.conditions, newCond()] })}>+ Add condition</button>}
        {res && <table className="rule-checks"><tbody>{res.checks.map((ch, k) => <tr key={k}>
          <td style={{ color: ch.ok ? GOOD : ch.ok === false ? BAD : WARN, width: 22 }}>{ch.ok ? "✓" : ch.ok === false ? "✗" : "?"}</td>
          <td>{byId[ch.field]?.label ?? ch.field} <b>{shown(ch.left, ch.field)}</b> {OP_WORDS[ch.op] ?? ch.op} {ch.other
            ? <>{byId[ch.other]?.label ?? ch.other} <b>{shown(ch.right, ch.other)}</b></> : <b>{shown(ch.right, ch.field)}</b>}</td>
        </tr>)}</tbody></table>}
      </div>;
    })}
    {edit && value.rules.length < 50 && <button onClick={addRule} disabled={!fields.length}>+ Add rule</button>}

    {test && <div className="rule-result">
      <b>Latest market reading</b> <span className="muted">({istDT(test.ts)})</span>: {
        test.entry_permitted ? <span style={{ color: GOOD }}>a paper trade would be allowed (BUY {test.direction})</span>
          : <span>no trade</span>}
      {!test.entry_permitted && test.required_confirmations.length > 0 &&
        <div className="muted" style={{ fontSize: 12.5 }}>Waiting for: {test.required_confirmations.join(", ")}</div>}
      {test.reasons[0] && <div className="muted" style={{ fontSize: 12.5 }}>{test.reasons.join(" · ")}</div>}
      {test.rule_mode === "off" && <div style={{ color: MUTED, fontSize: 12.5 }}>Rules are off, so they did not affect this result.</div>}
    </div>}
  </section>;
}
