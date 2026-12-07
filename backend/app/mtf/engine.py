"""Multi-timeframe view of NIFTY (SOW 7).

Price-based readings (WMA cross, EMA 50, candles, structure) come from the NIFTY index.
The index has no traded volume, so VWAP and volume readings come from the near-month
future, each compared with its own price (futures trade at a premium to spot).
"""
from dataclasses import asdict, dataclass
from typing import Literal

from app.indicators.engine import Snapshot

Trend = Literal["BULLISH", "BEARISH", "NEUTRAL", "WARMING_UP"]
ORDER = ["1m", "3m", "5m", "10m", "15m", "30m", "1h", "4h"]


@dataclass(frozen=True)
class TimeframeView:
    timeframe: str
    ts: str | None
    trend: Trend
    wma_cross: int            # +1 fast above slow, -1 below
    above_ema: bool | None
    above_vwap: bool | None   # future close vs future VWAP
    rel_volume: float | None  # future
    volume_supportive: bool | None
    bullish_candle: bool
    bearish_candle: bool
    bos: int
    sweep: int
    score: int                # -4..+4 count of agreeing price checks


def view(tf: str, idx: Snapshot | None, fut: Snapshot | None, high_rel_volume: float = 1.5) -> TimeframeView:
    if idx is None or not idx.ready:
        return TimeframeView(tf, idx.ts.isoformat() if idx else None, "WARMING_UP", 0, None, None,
                             None, None, False, False, 0, 0, 0)
    cross = 1 if idx.wma_fast > idx.wma_slow else -1 if idx.wma_fast < idx.wma_slow else 0
    above_ema = idx.close > idx.ema_trend
    above_vwap = (fut.close > fut.vwap) if fut and fut.vwap is not None else None
    relvol = fut.rel_volume if fut else None
    vol_ok = relvol >= 1.0 if relvol is not None else None

    checks = [cross, 1 if above_ema else -1]
    if above_vwap is not None:
        checks.append(1 if above_vwap else -1)
    checks.append(idx.direction)
    score = sum(checks)
    n = len(checks)
    trend: Trend = "BULLISH" if score >= n - 1 and cross == 1 else \
        "BEARISH" if score <= -(n - 1) and cross == -1 else "NEUTRAL"
    return TimeframeView(tf, idx.ts.isoformat(), trend, cross, above_ema, above_vwap, relvol,
                         vol_ok,
                         idx.bullish_candle, idx.bearish_candle, idx.bos, idx.sweep, score)


@dataclass(frozen=True)
class MTFState:
    active: str
    higher: str
    views: dict[str, TimeframeView]
    aligned_direction: Trend       # active and higher agree
    higher_supportive_bull: bool
    higher_supportive_bear: bool
    conflicts: list[str]           # timeframes disagreeing with the active one

    def to_dict(self) -> dict:
        d = asdict(self)
        d["views"] = {k: asdict(v) for k, v in self.views.items()}
        return d


def combine(views: dict[str, TimeframeView], active: str, higher: str) -> MTFState:
    a, h = views.get(active), views.get(higher)
    a_trend = a.trend if a else "WARMING_UP"
    h_trend = h.trend if h else "WARMING_UP"
    conflicts = [tf for tf in ORDER if tf in views and tf != active and a_trend in ("BULLISH", "BEARISH")
                 and views[tf].trend in ("BULLISH", "BEARISH") and views[tf].trend != a_trend]
    aligned: Trend = a_trend if a_trend == h_trend and a_trend in ("BULLISH", "BEARISH") else \
        "WARMING_UP" if "WARMING_UP" in (a_trend, h_trend) else "NEUTRAL"
    # "supportive" = higher TF not against us (bullish or neutral for calls)
    return MTFState(active, higher, views, aligned,
                    higher_supportive_bull=h_trend in ("BULLISH", "NEUTRAL"),
                    higher_supportive_bear=h_trend in ("BEARISH", "NEUTRAL"),
                    conflicts=conflicts)
