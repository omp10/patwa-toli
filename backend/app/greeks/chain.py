"""Compute IV and Greeks for a whole option chain snapshot.

1. Time to expiry: calendar time to 15:30 IST on expiry day.
2. Forward: implied from put-call parity on the strikes nearest spot
   (F = K + e^{rT} (C - P)), median of up to 3 strikes; falls back to S e^{rT}.
   This absorbs dividends and futures basis without guessing them.
3. Option price for IV: mid if the quote is two-sided and tight, else LTP.
4. IV per strike from the OUT-OF-THE-MONEY option (more liquid, less noise);
   the same IV is used for both CE and PE at that strike ("otm" policy).
"""
import math
import statistics
from dataclasses import dataclass
from datetime import date, datetime, time
from typing import Literal

from app.brokers.base import Instrument, OptionGreeks, Tick
from app.greeks.model import MIN_T, Greeks, greeks, implied_vol
from app.marketdata.clock import IST

EXPIRY_TIME = time(15, 30)


@dataclass(frozen=True)
class GreeksParams:
    risk_free_rate: float = 0.065
    max_spread_pct_for_mid: float = 5.0
    iv_policy: Literal["otm", "own"] = "otm"
    parity_strikes: int = 3


@dataclass(frozen=True)
class ChainMeta:
    ts: datetime
    expiry: date
    t_years: float
    spot: float
    forward: float
    forward_source: Literal["parity", "carry"]
    atm_strike: float
    atm_iv: float | None
    computed: int
    failed: int


def years_to_expiry(expiry: date, now: datetime) -> float:
    exp = datetime.combine(expiry, EXPIRY_TIME, tzinfo=IST)
    return max((exp - now).total_seconds() / (365 * 86400), MIN_T)


def option_price(t: Tick, max_spread_pct: float) -> float | None:
    if t.bid and t.ask and t.ask >= t.bid > 0:
        mid = (t.bid + t.ask) / 2
        if (t.ask - t.bid) / mid * 100 <= max_spread_pct:
            return mid
    return t.ltp if t.ltp and t.ltp > 0 else None


def implied_forward(pairs: dict[float, dict[str, float]], spot: float, T: float, r: float, n: int) -> tuple[float, str]:
    both = [k for k, v in pairs.items() if "CE" in v and "PE" in v]
    near = sorted(both, key=lambda k: abs(k - spot))[:n]
    fwds = [k + math.exp(r * T) * (pairs[k]["CE"] - pairs[k]["PE"]) for k in near]
    fwds = [f for f in fwds if 0.9 * spot < f < 1.1 * spot]  # discard broken quotes
    if fwds:
        return statistics.median(fwds), "parity"
    return spot * math.exp(r * T), "carry"


def enrich_chain(options: list[tuple[Instrument, Tick]], spot: float, now: datetime,
                 p: GreeksParams = GreeksParams()) -> tuple[dict[tuple[float, str], OptionGreeks], ChainMeta | None]:
    if not options:
        return {}, None
    expiry = options[0][0].expiry
    assert expiry is not None
    T = years_to_expiry(expiry, now)
    r = p.risk_free_rate

    prices: dict[float, dict[str, float]] = {}
    for inst, t in options:
        if inst.expiry != expiry:
            continue
        px = option_price(t, p.max_spread_pct_for_mid)
        if px is not None:
            prices.setdefault(inst.strike, {})[inst.kind] = px

    F, fsrc = implied_forward(prices, spot, T, r, p.parity_strikes)
    b = math.log(F / spot) / T  # carry implied by the forward

    own_iv: dict[tuple[float, str], float] = {}
    for k, sides in prices.items():
        for side, px in sides.items():
            iv = implied_vol(side, px, spot, k, T, r, b)
            if iv is not None:
                own_iv[(k, side)] = iv

    out: dict[tuple[float, str], OptionGreeks] = {}
    failed = 0
    for inst, _t in options:
        k, side = inst.strike, inst.kind
        if p.iv_policy == "otm":
            otm_side = "CE" if k >= F else "PE"
            iv = own_iv.get((k, otm_side)) or own_iv.get((k, side))
        else:
            iv = own_iv.get((k, side))
        if iv is None:
            failed += 1
            continue
        g: Greeks = greeks(side, spot, k, T, r, iv, b)
        out[(k, side)] = OptionGreeks(expiry, k, side, g.delta, g.gamma, g.theta, g.vega, iv * 100)

    strikes = sorted({i.strike for i, _ in options})
    atm = min(strikes, key=lambda k: abs(k - F))
    atm_ivs = [out[(atm, s)].iv for s in ("CE", "PE") if (atm, s) in out]
    meta = ChainMeta(now, expiry, T, spot, F, fsrc, atm, statistics.fmean(atm_ivs) if atm_ivs else None,
                     len(out), failed)
    return out, meta


def compare(local: dict[tuple[float, str], OptionGreeks], broker: dict[tuple[float, str], OptionGreeks]) -> dict:
    """Median absolute differences between our Greeks and the broker's (sanity check)."""
    common = [k for k in local if k in broker]
    if not common:
        return {"n": 0}
    return {
        "n": len(common),
        "iv_pts": statistics.median(abs(local[k].iv - broker[k].iv) for k in common),
        "delta": statistics.median(abs(local[k].delta - broker[k].delta) for k in common),
    }
