"""Which instruments to track right now (SOW 4.1-4.5): index, VIX, near future,
near-expiry options around ATM, and the NIFTY 50 stocks."""
from dataclasses import dataclass, field
from datetime import date

from app.brokers.base import Instrument


@dataclass
class Universe:
    index: Instrument
    vix: Instrument | None
    future: Instrument | None
    expiry: date
    expiries: list[date]
    strike_step: float
    atm: float
    options: list[Instrument] = field(default_factory=list)
    stocks: list[Instrument] = field(default_factory=list)

    @property
    def streamed(self) -> list[Instrument]:
        return [i for i in (self.index, self.vix, self.future) if i] + self.options + self.stocks

    @property
    def critical_tokens(self) -> set[str]:
        """Feeds whose staleness must block new entries."""
        return {i.token for i in (self.index, self.vix, self.future) if i}


def strike_step(strikes: list[float]) -> float:
    s = sorted(set(strikes))
    diffs = [b - a for a, b in zip(s, s[1:]) if b > a]
    if not diffs:
        raise ValueError("cannot infer strike interval")
    # most common gap, not the minimum: far strikes can have finer/odd gaps
    return max(set(diffs), key=diffs.count)


def build_universe(insts: list[Instrument], spot: float, today: date, strikes_each_side: int) -> Universe:
    index = next(i for i in insts if i.kind == "INDEX" and i.name == "NIFTY")
    vix = next((i for i in insts if i.kind == "INDEX" and i.name == "INDIA VIX"), None)
    futs = sorted((i for i in insts if i.kind == "FUT" and i.expiry and i.expiry >= today), key=lambda i: i.expiry)
    opts = [i for i in insts if i.kind in ("CE", "PE") and i.expiry and i.expiry >= today]
    expiries = sorted({i.expiry for i in opts})
    if not expiries:
        raise ValueError("no live NIFTY option expiries in instrument master")
    expiry = expiries[0]
    near = [i for i in opts if i.expiry == expiry]
    step = strike_step([i.strike for i in near])
    atm = round(spot / step) * step
    lo, hi = atm - strikes_each_side * step, atm + strikes_each_side * step
    chosen = sorted((i for i in near if lo <= i.strike <= hi), key=lambda i: (i.strike, i.kind))
    stocks = [i for i in insts if i.kind == "EQ"]
    return Universe(index, vix, futs[0] if futs else None, expiry, expiries, step, atm, chosen, stocks)


def needs_rebuild(u: Universe, spot: float, buffer_steps: int = 3, strikes_each_side: int = 10) -> bool:
    """Re-centre when spot has drifted near the edge of the subscribed strike window."""
    return abs(spot - u.atm) > (strikes_each_side - buffer_steps) * u.strike_step
