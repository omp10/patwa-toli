"""ATM / ITM contract selection and the Contract Suitability Score (SOW Parameters 08-09, 6.3, 8).

Market direction and contract choice are separate decisions: this module only answers
"if we buy a CALL (or PUT) now, which contract, and how suitable is it?"
"""
import math
from dataclasses import asdict, dataclass, field
from datetime import datetime, time

from app.analysis.inputs import AnalysisInputs, ContractQuote
from app.analysis.types import band, ramp
from app.greeks.model import expected_move
from app.marketdata.clock import IST
from app.strategy.config import Contract, Risk
from app.trading.exits import plan_exits

# weights of the Contract Suitability Score (sum 100)
CHECK_WEIGHTS = {"liquidity": 15, "spread": 15, "depth": 10, "delta": 15, "gamma": 10,
                 "theta": 10, "vega": 10, "premium": 10, "expiry": 5}
MANDATORY = {"liquidity", "spread", "delta", "premium", "theta", "expiry"}


@dataclass(frozen=True)
class Check:
    score: float     # 0..1
    passed: bool
    detail: str


@dataclass
class Candidate:
    quote: ContractQuote
    moneyness: str                  # ATM, ITM1, ITM2 ...
    checks: dict[str, Check]
    suitability: float              # 0..100
    passed: bool
    premium: float | None
    lots_by_budget: int
    failed: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        d = asdict(self)
        d["quote"]["expiry"] = self.quote.expiry.isoformat()
        return d


@dataclass
class Selection:
    side: str
    chosen: Candidate | None
    atm: Candidate | None
    alternatives: list[Candidate]
    reason: str

    def to_dict(self) -> dict:
        return {"side": self.side, "reason": self.reason,
                "chosen": self.chosen.to_dict() if self.chosen else None,
                "atm": self.atm.to_dict() if self.atm else None,
                "alternatives": [c.to_dict() for c in self.alternatives]}


def _premium(q: ContractQuote) -> float | None:
    if q.ask and q.ask > 0:
        return q.ask            # a buyer pays the ask, not the LTP (SOW 9.3)
    return q.ltp if q.ltp and q.ltp > 0 else None


def evaluate(q: ContractQuote, moneyness: str, x: AnalysisInputs, c: Contract, risk: Risk) -> Candidate:
    checks: dict[str, Check] = {}
    prem = _premium(q)
    lot = max(q.lot_size, 1)

    # liquidity
    vol = q.volume or 0
    if q.oi is None:      # OI unknown (chains rebuilt from candles): judge on volume alone, and say so
        checks["liquidity"] = Check(ramp(vol, 0, c.min_volume), vol >= c.min_volume,
                                    f"volume {vol:,}, OI unavailable")
    else:
        oi = q.oi
        checks["liquidity"] = Check(min(ramp(vol, 0, c.min_volume), ramp(oi, 0, c.min_oi)),
                                    vol >= c.min_volume and oi >= c.min_oi, f"volume {vol:,}, OI {oi:,}")
    # spread
    if q.bid and q.ask and q.ask >= q.bid > 0:
        mid = (q.bid + q.ask) / 2
        pct = (q.ask - q.bid) / mid * 100
        checks["spread"] = Check(1 - ramp(pct, c.max_spread_pct / 2, c.max_spread_pct * 1.5),
                                 pct <= c.max_spread_pct, f"spread {pct:.2f}% (max {c.max_spread_pct}%)")
    else:
        checks["spread"] = Check(0, False, "no two-sided quote")
    # depth
    if q.bid_qty is not None and q.ask_qty is not None:
        lots = min(q.bid_qty, q.ask_qty) / lot
        checks["depth"] = Check(ramp(lots, 0, c.min_depth_lots), lots >= c.min_depth_lots,
                                f"best bid/ask depth {lots:.1f} lots")
    else:
        checks["depth"] = Check(0.5, True, "depth unavailable")

    iv = (q.iv / 100) if q.iv else None
    em = expected_move(x.spot, iv, c.holding_minutes) if (iv and x.spot) else None

    # delta
    kind = ("atm_" if moneyness == "ATM" else "itm_") + ("call" if q.side == "CE" else "put")
    lo, hi = c.delta_ranges[kind]
    if q.delta is not None:
        s = band(abs(q.delta), lo, hi, 0.1)
        checks["delta"] = Check(s, s >= 0.5, f"|delta| {abs(q.delta):.2f} (target {lo}-{hi})")
    else:
        checks["delta"] = Check(0, False, "delta unavailable")
    # gamma: share of premium a typical move earns from convexity alone
    glo, ghi = c.gamma_share
    if q.gamma is not None and em and prem:
        share = 0.5 * q.gamma * em * em / prem
        checks["gamma"] = Check(band(share, glo, ghi, ghi), share <= ghi * 1.5,
                                f"gamma share {share:.3f} of premium (band {glo}-{ghi})")
    else:
        checks["gamma"] = Check(0.5, True, "gamma or IV unavailable")
    # theta: decay over holding period vs expected directional gain
    tgood, tmax = c.theta_to_move
    if q.theta is not None and q.delta is not None and em:
        decay = -q.theta * c.holding_minutes / (24 * 60)
        gain = abs(q.delta) * em
        ratio = decay / gain if gain > 0 else math.inf
        checks["theta"] = Check(1 - ramp(ratio, tgood, tmax), ratio <= tmax,
                                f"decay {decay:.2f} vs expected gain {gain:.2f} over {c.holding_minutes:.0f}m "
                                f"(ratio {ratio:.2f}, max {tmax})")
    else:
        checks["theta"] = Check(0, False, "theta/delta/IV unavailable")
    # vega: is volatility expensive, and is it contracting?
    fair, dear = c.iv_rv
    parts, notes = [], []
    if iv and x.realized_vol:
        ratio = iv / x.realized_vol
        parts.append(1 - ramp(ratio, fair, dear))
        notes.append(f"IV/RV {ratio:.2f}")
    if x.atm_iv is not None and x.atm_iv_then is not None:
        drop = x.atm_iv_then - x.atm_iv
        parts.append(0.5 if drop >= c.iv_drop_pts else 1.0)
        notes.append(f"ATM IV {x.atm_iv_then:.1f}->{x.atm_iv:.1f}")
    vs = min(parts) if parts else 0.7
    checks["vega"] = Check(vs, vs > 0, ", ".join(notes) or "no IV history / realized vol yet")
    # premium vs risk budget
    budget = risk.capital * risk.risk_per_trade_pct / 100
    lots_ok = 0
    if prem:
        # same stop rule the trader will use (ATR or premium %), so the lot check matches the real sizing
        risk_per_lot = plan_exits(prem, risk, q.delta, (getattr(x, "nifty", None) or {}).get("atr")).stop_distance * lot
        lots_ok = int(budget // risk_per_lot) if risk_per_lot > 0 else 0
        in_range = c.min_premium <= prem <= c.max_premium
        checks["premium"] = Check(1.0 if (lots_ok >= 1 and in_range) else 0.0, lots_ok >= 1 and in_range,
                                  f"premium {prem:.2f} x lot {lot}; risk/lot {risk_per_lot:.0f} vs budget "
                                  f"{budget:.0f} -> {lots_ok} lot(s)")
    else:
        checks["premium"] = Check(0, False, "no price")
    # expiry
    now_ist = x.now.astimezone(IST)
    if q.expiry == now_ist.date():
        cut = time.fromisoformat(c.expiry_day_cutoff)
        ok = c.allow_expiry_day and now_ist.time() < cut
        checks["expiry"] = Check(0.5 if ok else 0.0, ok, f"expiry day (cutoff {c.expiry_day_cutoff})")
    else:
        days = (q.expiry - now_ist.date()).days
        checks["expiry"] = Check(1.0, True, f"{days} day(s) to expiry")

    suit = sum(CHECK_WEIGHTS[k] * checks[k].score for k in CHECK_WEIGHTS)
    failed = [k for k in MANDATORY if not checks[k].passed]
    return Candidate(q, moneyness, checks, round(suit, 2), not failed, prem, lots_ok, sorted(failed))


def select(side: str, x: AnalysisInputs, c: Contract, risk: Risk) -> Selection:
    if not x.spot or not x.strike_step or not x.chain:
        return Selection(side, None, None, [], "no option chain")
    strikes = sorted({k for (k, s) in x.chain if s == side})
    if not strikes:
        return Selection(side, None, None, [], "no contracts")
    atm_k = min(strikes, key=lambda k: abs(k - x.spot))
    sign = -1 if side == "CE" else 1  # ITM calls are below spot, ITM puts above
    atm = evaluate(x.chain[(atm_k, side)], "ATM", x, c, risk) if (atm_k, side) in x.chain else None
    itm = []
    for d in range(1, c.itm_depth + 1):
        k = atm_k + sign * d * x.strike_step
        if (k, side) in x.chain:
            itm.append(evaluate(x.chain[(k, side)], f"ITM{d}", x, c, risk))
    best_itm = max((i for i in itm if i.passed), key=lambda i: i.suitability, default=None)

    if atm and atm.passed and not (best_itm and best_itm.suitability >= atm.suitability + c.itm_preference_margin):
        return Selection(side, atm, atm, itm, "ATM passes all checks")
    if best_itm:
        why = "ATM failed: " + ", ".join(atm.failed) if atm and not atm.passed else "ITM materially more suitable"
        return Selection(side, best_itm, atm, itm, why)
    why = "no contract passes: ATM failed " + (", ".join(atm.failed) if atm else "missing")
    return Selection(side, None, atm, itm, why)
