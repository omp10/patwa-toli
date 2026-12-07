"""Initial stop and targets for a new long option position (SOW 10.3). Pure: no I/O.

Stop distance, in option premium:
  premium_pct  entry x stop_loss_pct / 100 (the original rule)
  atr          |delta| x NIFTY ATR x atr_multiplier: the index move the stop allows, translated
               into premium through the option's delta. A volatile market gets a wider stop and,
               because sizing divides by it, fewer lots for the same rupee risk.

Targets, as distances above entry:
  rr           stop distance x target_rr[i] (T1 = 1R, T2 = 2R by default: a 2:1 reward-to-risk)
  points       |delta| x target_points[i]: the premium gain if NIFTY moves that many points

max_rr caps every target at max_rr x the stop distance.

Delta and ATR come from the decision. When either is missing the plan falls back to the
premium-percentage stop / R-multiple targets and says so in `basis`, so a trade never goes
out without a stop.
"""
from dataclasses import asdict, dataclass

from app.strategy.config import Risk

MIN_STOP_PCT = 5      # a stop tighter than this % of premium is inside the spread: widen it
MAX_STOP_PCT = 60     # never risk more than this % of the premium on the initial stop


@dataclass(frozen=True)
class ExitPlan:
    stop_distance: float          # premium points below entry
    target_distances: tuple[float, float]
    stop_mode: str                # the mode actually used (after any fallback)
    target_mode: str
    basis: str                    # human-readable explanation, stored with the trade

    def levels(self, entry: float) -> tuple[float, float, float]:
        """(stop, T1, T2) as premium prices, before tick rounding."""
        return (entry - self.stop_distance, entry + self.target_distances[0], entry + self.target_distances[1])

    def to_dict(self) -> dict:
        return asdict(self)


def plan_exits(entry: float, r: Risk, delta: float | None = None, atr: float | None = None) -> ExitPlan:
    notes: list[str] = []
    d = abs(delta) if delta else None

    stop_mode = r.stop_mode
    if stop_mode == "atr" and not (d and atr and atr > 0):
        notes.append("ATR stop unavailable (" + ("no delta" if not d else "no ATR yet") +
                     f"), used {r.stop_loss_pct:g}% of premium")
        stop_mode = "premium_pct"
    if stop_mode == "atr":
        dist = d * atr * r.atr_multiplier
        notes.append(f"stop = |delta| {d:.2f} x ATR {atr:.1f} x {r.atr_multiplier:g} = {dist:.2f}")
        lo, hi = entry * MIN_STOP_PCT / 100, entry * MAX_STOP_PCT / 100
        if dist < lo:
            dist = lo
            notes.append(f"widened to the {MIN_STOP_PCT}% minimum ({lo:.2f})")
        elif dist > hi:
            dist = hi
            notes.append(f"capped at {MAX_STOP_PCT}% of premium ({hi:.2f})")
    else:
        dist = entry * r.stop_loss_pct / 100
        if not notes:
            notes.append(f"stop = {r.stop_loss_pct:g}% of premium = {dist:.2f}")

    target_mode = r.target_mode
    if target_mode == "points" and not d:
        notes.append("points target needs delta, used R multiples")
        target_mode = "rr"
    if target_mode == "points":
        tg = [d * pts for pts in r.target_points[:2]]
        notes.append("targets = |delta| x " + " / ".join(f"{p:g}" for p in r.target_points[:2]) + " NIFTY points")
    else:
        tg = [dist * k for k in r.target_rr[:2]]
        notes.append("targets = " + " / ".join(f"{k:g}R" for k in r.target_rr[:2]))
    if r.max_rr:
        cap = dist * r.max_rr
        if any(t > cap for t in tg):
            notes.append(f"capped at {r.max_rr:g}R ({cap:.2f})")
            tg = [min(t, cap) for t in tg]
    return ExitPlan(round(dist, 4), (round(tg[0], 4), round(tg[1], 4)), stop_mode, target_mode, "; ".join(notes))
