"""Shared types for the ten analytical parameters (SOW 5, 6.2)."""
from dataclasses import asdict, dataclass, field

PARAMETERS = ["open_interest", "heavyweights", "india_vix", "delta", "gamma", "theta", "vega", "atm_itm", "eps"]


def clamp(x: float, lo: float = -1.0, hi: float = 1.0) -> float:
    return max(lo, min(hi, x))


def ramp(x: float, lo: float, hi: float) -> float:
    """0 at/below lo, 1 at/above hi, linear between."""
    if hi == lo:
        return 1.0 if x >= hi else 0.0
    return clamp((x - lo) / (hi - lo), 0.0, 1.0)


def band(x: float, lo: float, hi: float, soft: float) -> float:
    """1 inside [lo, hi], falling linearly to 0 at `soft` outside the band."""
    if lo <= x <= hi:
        return 1.0
    d = lo - x if x < lo else x - hi
    return clamp(1 - d / soft, 0.0, 1.0) if soft > 0 else 0.0


@dataclass(frozen=True)
class Evidence:
    name: str
    signal: float      # -1 (fully bearish) .. +1 (fully bullish)
    weight: float
    detail: str


@dataclass
class Reading:
    """Normalized output of one parameter. bullish/bearish are each 0..1 and independent:
    conflicting evidence can raise both. Phase 5 multiplies them by the parameter weight."""
    parameter: str
    available: bool
    bullish: float
    bearish: float
    evidence: list[Evidence] = field(default_factory=list)
    details: dict = field(default_factory=dict)
    flags: list[str] = field(default_factory=list)   # "NO_TRADE:<why>" or "RISK:<why>"
    reason: str | None = None

    @classmethod
    def from_evidence(cls, parameter: str, evidence: list[Evidence], details: dict | None = None,
                      flags: list[str] | None = None) -> "Reading":
        total = sum(e.weight for e in evidence)
        if total <= 0:
            return cls.unavailable(parameter, "no usable evidence", details)
        bull = sum(e.weight * max(e.signal, 0) for e in evidence) / total
        bear = sum(e.weight * max(-e.signal, 0) for e in evidence) / total
        return cls(parameter, True, round(bull, 4), round(bear, 4), evidence, details or {}, flags or [])

    @classmethod
    def sides(cls, parameter: str, bullish: float, bearish: float, details: dict | None = None,
              flags: list[str] | None = None, evidence: list[Evidence] | None = None) -> "Reading":
        return cls(parameter, True, round(clamp(bullish, 0, 1), 4), round(clamp(bearish, 0, 1), 4),
                   evidence or [], details or {}, flags or [])

    @classmethod
    def unavailable(cls, parameter: str, reason: str, details: dict | None = None) -> "Reading":
        return cls(parameter, False, 0.0, 0.0, [], details or {}, [], reason)

    def to_dict(self) -> dict:
        return asdict(self)
