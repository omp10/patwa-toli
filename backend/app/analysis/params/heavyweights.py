"""Parameter 02 - NIFTY heavyweight participation (SOW 5 P02). Weighted, never one stock."""
import math

from app.analysis.inputs import AnalysisInputs
from app.analysis.types import Evidence, Reading, clamp
from app.strategy.config import HeavyweightsConfig


def analyse(x: AnalysisInputs, cfg: HeavyweightsConfig, high_rel_volume: float = 1.5) -> Reading:
    P = "heavyweights"
    stocks = [s for s in x.stocks if s.ltp and s.prev_close]
    if len(stocks) < 10:
        return Reading.unavailable(P, f"only {len(stocks)} constituents have prices")
    flags: list[str] = []
    known = [s.weight for s in stocks if s.weight]
    if len(known) < len(stocks):
        flags.append("RISK:equal_weights_used")  # weights file incomplete
        wts = {s.name: 1.0 for s in stocks}
    else:
        wts = {s.name: s.weight for s in stocks}
    tot = sum(wts.values())
    wts = {k: v / tot for k, v in wts.items()}

    chg = {s.name: (s.ltp / s.prev_close - 1) * 100 for s in stocks}
    contrib = {n: wts[n] * c for n, c in chg.items()}          # in % of index
    total = sum(contrib.values())
    abs_total = sum(abs(v) for v in contrib.values()) or 1
    top = max(contrib, key=lambda n: abs(contrib[n]))
    top_share = abs(contrib[top]) / abs_total
    ranked = sorted(contrib.items(), key=lambda kv: kv[1])
    w = cfg.weights
    ev = [Evidence("contribution", clamp(math.tanh(total / cfg.contribution_scale_pct)), w["contribution"],
                   f"weighted contribution {total:+.2f}% (top: {top} {contrib[top]:+.2f}%)")]

    with_vwap = [s for s in stocks if s.vwap and s.close]
    if with_vwap:
        sw = sum(wts[s.name] for s in with_vwap)
        above = sum(wts[s.name] for s in with_vwap if s.close > s.vwap) / sw
        ev.append(Evidence("vwap", 2 * above - 1, w["vwap"], f"{above:.0%} of weight above VWAP"))
    with_ma = [s for s in stocks if s.wma_fast is not None and s.wma_slow is not None]
    if with_ma:
        sw = sum(wts[s.name] for s in with_ma)
        up = sum(wts[s.name] for s in with_ma if s.wma_fast > s.wma_slow) / sw
        ev.append(Evidence("momentum", 2 * up - 1, w["momentum"], f"{up:.0%} of weight with WMA3 > WMA10"))
    active = [s for s in stocks if s.rel_volume is not None and s.rel_volume >= high_rel_volume]
    if active:
        sw = sum(wts[s.name] for s in active)
        net = sum(wts[s.name] * (1 if chg[s.name] > 0 else -1) for s in active) / sw
        ev.append(Evidence("volume", net, w["volume"], f"{len(active)} stocks on high volume, net {net:+.2f}"))

    if top_share > cfg.max_single_share:
        ev = [Evidence(e.name, e.signal * 0.5, e.weight, e.detail + " [halved: concentrated]") for e in ev]
        flags.append(f"RISK:single_stock_driven:{top}")
    details = {
        "advancers": sum(c > 0 for c in chg.values()), "decliners": sum(c < 0 for c in chg.values()),
        "weighted_contribution_pct": total, "top_share": top_share,
        "top_positive": [{"name": n, "pct": round(v, 3)} for n, v in ranked[::-1][:5] if v > 0],
        "top_negative": [{"name": n, "pct": round(v, 3)} for n, v in ranked[:5] if v < 0],
    }
    return Reading.from_evidence(P, ev, details, flags)
