"""Intelligent Decision & Scoring Engine (SOW 3.3, 6). Pure: no I/O.

  1. Weighted bullish and bearish scores, 0-100, from the parameter readings (6.1, 6.2).
     Disabled parameters are removed and the remaining weights rescaled to 100;
     UNAVAILABLE parameters score 0 (missing data never helps a trade).
  2. Conflict penalty: directional parameters strongly favouring the other side
     reduce the leading side's score (6.4).
  3. Direction needs a minimum score difference; otherwise NEUTRAL.
  4. Score band: A+ / QUALIFIED / WATCH / NO_TRADE (6.4). A+ is a strategy-defined
     quality category, not a probability of profit.
  5. Entry permission additionally requires: a completed candle, required parameters
     available, a contract passing its own suitability threshold, and no NO_TRADE flag.
     Risk restrictions (Phase 6) are checked later and override everything.
  6. Strategy rules (cfg.rules, built in the admin panel) can confirm the score, replace it as the
     source of direction ("rules only"), or block entries. They never bypass the checks in 5.
"""
from dataclasses import asdict, dataclass, field
from datetime import datetime
from typing import Literal

from app.decision import rules as rule_engine
from app.strategy.config import StrategyConfig

Condition = Literal["BULLISH", "BEARISH", "NEUTRAL", "NO_TRADE"]
Band = Literal["A_PLUS", "QUALIFIED", "WATCH", "NO_TRADE"]
LABEL = {"A_PLUS": "A+ setup", "QUALIFIED": "qualified setup", "WATCH": "watch / wait", "NO_TRADE": "no trade"}


@dataclass
class ParamScore:
    parameter: str
    weight: float           # effective weight after rescaling
    available: bool
    bullish_points: float
    bearish_points: float


@dataclass
class Decision:
    ts: datetime
    timeframe: str
    trigger: str
    condition: Condition
    direction: Literal["CALL", "PUT"] | None
    classification: Band
    bullish_score: float
    bearish_score: float
    bullish_raw: float
    bearish_raw: float
    score_difference: float
    conflict_penalty: float
    supporting: list[str]
    conflicting: list[str]
    missing: list[str]
    required_confirmations: list[str]
    contract: dict | None            # chosen contract for the leading direction
    contract_score: float | None
    contract_ok: bool
    entry_permitted: bool
    reasons: list[str]
    no_trade_reason: str | None
    flags: list[str]
    params: list[ParamScore] = field(default_factory=list)
    strategy_version: str = ""
    nifty_atr: float | None = None   # NIFTY ATR on the decision timeframe (ATR stop)
    rule_mode: str = "off"           # strategy rules: off | confirm | only
    rules: list[dict] = field(default_factory=list)   # each enabled rule: matched?, and every check's values

    def to_dict(self) -> dict:
        d = asdict(self)
        d["ts"] = self.ts.isoformat()
        return d


def band(score: float, cfg: StrategyConfig) -> Band:
    t = cfg.thresholds
    if score >= t.a_plus:
        return "A_PLUS"
    if score >= t.qualified:
        return "QUALIFIED"
    if score >= t.watch:
        return "WATCH"
    return "NO_TRADE"


def effective_weights(cfg: StrategyConfig) -> dict[str, float]:
    raw = {p: w for p, w in cfg.weights.model_dump().items() if cfg.decision.enabled.get(p, True)}
    total = sum(raw.values())
    return {p: w * 100 / total for p, w in raw.items()} if total else {}


def decide(analysis: dict, cfg: StrategyConfig, trigger: str | None = None) -> Decision:
    """`analysis` is AnalysisResult.to_dict() (same shape as stored / published)."""
    dc = cfg.decision
    trigger = trigger or analysis.get("trigger", "unknown")
    readings: dict = analysis["readings"]
    weights = effective_weights(cfg)

    params: list[ParamScore] = []
    bull = bear = 0.0
    missing = []
    for p, w in weights.items():
        r = readings.get(p) or {"available": False, "bullish": 0, "bearish": 0}
        if not r["available"]:
            missing.append(p)
        bp, sp = w * r["bullish"], w * r["bearish"]
        bull, bear = bull + bp, bear + sp
        params.append(ParamScore(p, round(w, 3), r["available"], round(bp, 2), round(sp, 2)))

    leading = "BULLISH" if bull >= bear else "BEARISH"
    supporting, conflicting, penalty = _lean(weights, readings, dc, leading)

    bull_f = max(bull - (penalty if leading == "BULLISH" else 0), 0)
    bear_f = max(bear - (penalty if leading == "BEARISH" else 0), 0)
    lead_score = bull_f if leading == "BULLISH" else bear_f
    diff = abs(bull_f - bear_f)
    cls = band(lead_score, cfg)

    flags = list(analysis.get("flags", []))
    hard = [f for f in flags if f.startswith("NO_TRADE")]
    reasons: list[str] = []
    no_trade_reason = None

    # strategy rules (rule builder)
    mode = cfg.rules.mode
    rule_results: list[dict] = []
    if mode != "off":
        ctx = rule_engine.context(analysis, bull_f, bear_f, diff)
        rule_results = [rule_engine.evaluate(r, ctx) for r in cfg.rules.rules if r.enabled]
    fired = {a: [r["name"] for r in rule_results if r["matched"] and r["action"] == a]
             for a in ("BUY_CALL", "BUY_PUT", "BLOCK")}
    has_buy_rules = any(r["action"] != "BLOCK" for r in rule_results)
    if mode == "only" and bool(fired["BUY_CALL"]) != bool(fired["BUY_PUT"]):
        leading = "BULLISH" if fired["BUY_CALL"] else "BEARISH"
        supporting, conflicting, _ = _lean(weights, readings, dc, leading)
        lead_score = bull_f if leading == "BULLISH" else bear_f

    if hard:
        condition: Condition = "NO_TRADE"
        no_trade_reason = "; ".join(h.split(":", 1)[1] for h in hard)
        reasons.append(f"blocked: {no_trade_reason}")
    elif missing_required := [p for p in dc.required if p in missing]:
        condition = "NO_TRADE"
        no_trade_reason = "required parameter unavailable: " + ", ".join(missing_required)
        reasons.append(no_trade_reason)
    elif mode == "only":
        calls, puts = fired["BUY_CALL"], fired["BUY_PUT"]
        if calls and puts:
            condition = "NEUTRAL"
            reasons.append(f"rules disagree: CALL ({', '.join(calls)}) and PUT ({', '.join(puts)}) both matched")
        elif not calls and not puts:
            condition = "NEUTRAL"
            reasons.append("no BUY rule matched")
        else:
            condition = leading
            reasons.append(f"rule {', '.join(calls or puts)} → BUY {'CALL' if calls else 'PUT'}")
        cls = "QUALIFIED" if condition != "NEUTRAL" else "WATCH"
    elif diff < cfg.thresholds.min_score_difference:
        condition = "NEUTRAL"
        reasons.append(f"scores too close ({bull_f:.1f} vs {bear_f:.1f}, need a gap of "
                       f"{cfg.thresholds.min_score_difference:.0f})")
    elif cls == "NO_TRADE":
        condition = "NO_TRADE"
        no_trade_reason = f"{leading.lower()} score {lead_score:.1f} below {cfg.thresholds.watch:.0f}"
        reasons.append(no_trade_reason)
    else:
        condition = leading
        other = bear_f if leading == "BULLISH" else bull_f
        reasons.append(f"{leading.lower()} {lead_score:.1f} vs {other:.1f} ({LABEL[cls]})")

    # contract for the leading direction
    side = "CE" if leading == "BULLISH" else "PE"
    sel = (analysis.get("selections") or {}).get(side) or {}
    chosen = sel.get("chosen")
    cscore = chosen["suitability"] if chosen else None
    contract_ok = bool(chosen and chosen["passed"] and cscore >= cfg.thresholds.min_contract_score)

    confirmations = []
    directional = condition in ("BULLISH", "BEARISH")
    if directional:
        if mode != "only" and cls not in dc.entry_classes:
            nxt = cfg.thresholds.qualified
            confirmations.append(f"{leading.lower()} score {lead_score:.1f} must reach {nxt:.0f}")
        if mode == "confirm" and has_buy_rules and not fired["BUY_CALL" if leading == "BULLISH" else "BUY_PUT"]:
            confirmations.append(f"a BUY {'CALL' if leading == 'BULLISH' else 'PUT'} rule must match")
        if fired["BLOCK"]:
            confirmations.append("blocked by rule: " + ", ".join(fired["BLOCK"]))
        if not contract_ok:
            confirmations.append("contract: " + (f"suitability {cscore:.0f} < {cfg.thresholds.min_contract_score:.0f}"
                                                 if chosen else sel.get("reason", "no eligible contract")))
        if not trigger.startswith("close_"):
            confirmations.append("wait for candle close (this reading is provisional)")
        if conflicting:
            reasons.append("conflicts: " + ", ".join(conflicting))
    entry = directional and not confirmations

    return Decision(
        ts=datetime.fromisoformat(analysis["ts"]), timeframe=analysis["timeframe"], trigger=trigger,
        condition=condition, direction=("CALL" if condition == "BULLISH" else "PUT") if directional else None,
        classification=cls if condition != "NO_TRADE" else "NO_TRADE",
        bullish_score=round(bull_f, 2), bearish_score=round(bear_f, 2),
        bullish_raw=round(bull, 2), bearish_raw=round(bear, 2), score_difference=round(diff, 2),
        conflict_penalty=round(penalty, 2), supporting=supporting, conflicting=conflicting, missing=missing,
        required_confirmations=confirmations, contract=chosen, contract_score=cscore, contract_ok=contract_ok,
        entry_permitted=entry, reasons=reasons, no_trade_reason=no_trade_reason, flags=flags, params=params,
        strategy_version=cfg.version, nifty_atr=(analysis.get("summary") or {}).get("nifty_atr"),
        rule_mode=mode, rules=rule_results,
    )


def _lean(weights: dict[str, float], readings: dict, dc, leading: str) -> tuple[list[str], list[str], float]:
    """Parameters supporting `leading`, directional ones clearly favouring the other side, and their penalty."""
    own, opp = ("bullish", "bearish") if leading == "BULLISH" else ("bearish", "bullish")
    supporting, conflicting, penalty = [], [], 0.0
    for p in weights:
        r = readings.get(p)
        if not r or not r["available"]:
            continue
        if r[own] >= dc.support_min and r[own] > r[opp]:
            supporting.append(p)
        if p in dc.directional and r[opp] >= dc.conflict_min_opposite and r[opp] > r[own]:
            conflicting.append(p)
            penalty += weights[p] * (r[opp] - r[own]) * dc.conflict_factor
    return supporting, conflicting, penalty
