"""Parameter 01 - Open Interest (SOW 5 P01).

Every OI change is read together with the premium move, never alone:
  OI up   + premium up   -> fresh buying  (long buildup)
  OI up   + premium down -> fresh writing (short buildup)
  OI down + premium up   -> short covering
  OI down + premium down -> long unwinding
Then mapped to index direction: put writing / call short-covering / call buying are bullish, etc.
"""
import math

from app.analysis.inputs import AnalysisInputs
from app.analysis.types import Evidence, Reading, clamp
from app.strategy.config import OIConfig

# (side, classification) -> direction for the index
FLOW_SIGNAL = {
    ("PE", "short_buildup"): +1.0,   # put writing: support being built
    ("CE", "short_covering"): +0.7,  # call writers exiting
    ("CE", "long_buildup"): +0.6,    # call buying
    ("PE", "long_unwinding"): +0.4,  # put buyers exiting
    ("CE", "short_buildup"): -1.0,   # call writing: resistance being built
    ("PE", "short_covering"): -0.7,
    ("PE", "long_buildup"): -0.6,
    ("CE", "long_unwinding"): -0.4,
}
FUT_SIGNAL = {"long_buildup": 1.0, "short_covering": 0.7, "short_buildup": -1.0, "long_unwinding": -0.7}


def classify(price_change: float, oi_change: float) -> str | None:
    if price_change == 0 or oi_change == 0:
        return None
    if oi_change > 0:
        return "long_buildup" if price_change > 0 else "short_buildup"
    return "short_covering" if price_change > 0 else "long_unwinding"


def _max_oi_strike(chain, side):
    rows = [(k, q.oi) for (k, s), q in chain.items() if s == side and q.oi]
    return max(rows, key=lambda r: r[1])[0] if rows else None


def analyse(x: AnalysisInputs, cfg: OIConfig) -> Reading:
    P = "open_interest"
    if not x.chain or not x.spot or not x.strike_step:
        return Reading.unavailable(P, "no option chain")
    w = cfg.weights
    ev: list[Evidence] = []
    details: dict = {}

    # PCR over tracked strikes
    pe = sum(q.oi or 0 for (k, s), q in x.chain.items() if s == "PE")
    ce = sum(q.oi or 0 for (k, s), q in x.chain.items() if s == "CE")
    pcr = pe / ce if ce else None
    details["pcr"] = pcr
    support, resistance = _max_oi_strike(x.chain, "PE"), _max_oi_strike(x.chain, "CE")
    details.update(support=support, resistance=resistance)

    # futures positioning
    if x.fut_price_change is not None and x.fut_oi_change is not None:
        cls = classify(x.fut_price_change, x.fut_oi_change)
        details["futures"] = cls
        if cls:
            ev.append(Evidence("futures", FUT_SIGNAL[cls], w["futures"],
                               f"futures {cls.replace('_', ' ')} (price {x.fut_price_change:+.1f}, "
                               f"OI {x.fut_oi_change:+,})"))

    if x.chain_prev:
        # strike-wise option flow near ATM
        atm = round(x.spot / x.strike_step) * x.strike_step
        band = cfg.atm_band_strikes
        num = den = 0.0
        flows = []
        for (k, side), q in x.chain.items():
            p = x.chain_prev.get((k, side))
            dist = abs(k - atm) / x.strike_step
            if p is None or dist > band or q.oi is None or p.oi is None or q.ltp is None or p.ltp is None:
                continue
            d_oi = q.oi - p.oi
            if abs(d_oi) < (p.oi or 1) * cfg.min_oi_change_pct / 100:
                continue
            cls = classify(q.ltp - p.ltp, d_oi)
            if not cls:
                continue
            wt = abs(d_oi) * (1 - dist / (band + 1))
            s = FLOW_SIGNAL[(side, cls)]
            num += s * wt
            den += wt
            flows.append({"strike": k, "side": side, "type": cls, "oi_change": d_oi})
        details["flows"] = sorted(flows, key=lambda f: -abs(f["oi_change"]))[:8]
        if den:
            net = num / den
            top = details["flows"][0]
            ev.append(Evidence("option_flow", net, w["option_flow"],
                               f"near-ATM option flow {net:+.2f} (largest: {top['side']} {top['strike']:.0f} "
                               f"{top['type'].replace('_', ' ')})"))

        # PCR change
        pe0 = sum(q.oi or 0 for (k, s), q in x.chain_prev.items() if s == "PE")
        ce0 = sum(q.oi or 0 for (k, s), q in x.chain_prev.items() if s == "CE")
        if pcr is not None and ce0:
            d = pcr - pe0 / ce0
            details["pcr_change"] = d
            ev.append(Evidence("pcr_change", clamp(math.tanh(d / 0.05)), w["pcr_change"],
                               f"PCR {pe0 / ce0:.2f} -> {pcr:.2f}"))

        # support / resistance shifting
        s0, r0 = _max_oi_strike(x.chain_prev, "PE"), _max_oi_strike(x.chain_prev, "CE")
        moves = [(support - s0) if support and s0 else 0, (resistance - r0) if resistance and r0 else 0]
        shift = sum(1 if m > 0 else -1 if m < 0 else 0 for m in moves) / 2
        if any(moves):
            ev.append(Evidence("level_shift", shift, w["level_shift"],
                               f"support {s0}->{support}, resistance {r0}->{resistance}"))

    if not ev:
        return Reading.unavailable(P, "no OI changes yet (need two chain snapshots or futures OI)", details)
    return Reading.from_evidence(P, ev, details)
