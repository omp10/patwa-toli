"""Parameter 03 - India VIX (SOW 5 P03). Environment suitability for BUYING options.
Not directional: the same reading is given to both sides; abnormal conditions raise flags."""
from app.analysis.inputs import AnalysisInputs
from app.analysis.types import Evidence, Reading
from app.strategy.config import VixConfig


def analyse(x: AnalysisInputs, cfg: VixConfig, iv_rv_expensive: float = 1.8) -> Reading:
    P = "india_vix"
    if not x.vix:
        return Reading.unavailable(P, "no VIX data")
    s, notes, flags = 1.0, [], []
    if x.vix >= cfg.abnormal:
        flags.append(f"NO_TRADE:vix_abnormal_{x.vix:.1f}")
        s *= 0.2
        notes.append(f"VIX {x.vix:.1f} abnormal (>= {cfg.abnormal})")
    elif x.vix > cfg.max:
        s *= 0.5
        notes.append(f"VIX {x.vix:.1f} above {cfg.max}: premiums expensive")
    elif x.vix < cfg.min:
        s *= 0.6
        notes.append(f"VIX {x.vix:.1f} below {cfg.min}: little movement expected")
    else:
        notes.append(f"VIX {x.vix:.1f} within {cfg.min}-{cfg.max}")
    if x.vix_window_change_pct is not None and x.vix_window_change_pct >= cfg.spike_pct:
        flags.append("RISK:vix_spike")
        s *= 0.6
        notes.append(f"VIX +{x.vix_window_change_pct:.1f}% in {cfg.spike_window_minutes}m")
    day = (x.vix / x.vix_prev_close - 1) * 100 if x.vix_prev_close else None
    if day is not None and day <= -cfg.fall_pct:
        s *= 0.8
        notes.append(f"VIX {day:+.1f}% today: option decay concern")
    if x.atm_iv and x.realized_vol:
        ratio = x.atm_iv / 100 / x.realized_vol
        if ratio > iv_rv_expensive:
            s *= 0.7
            notes.append(f"ATM IV {ratio:.1f}x realized vol")
    details = {"vix": x.vix, "day_change_pct": day, "window_change_pct": x.vix_window_change_pct,
               "suitability": round(s, 3)}
    return Reading.sides(P, s, s, details, flags, [Evidence("vix", 0.0, 1.0, "; ".join(notes))])
