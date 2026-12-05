"""Session tags for 'results by market condition' (SOW 12.3). A session can carry several tags.
Tags describe the WHOLE day, so they are used only to group results afterwards, never to decide."""
from datetime import date

from app.brokers.base import Bar
from app.strategy.config import MarketConditionRules

TAGS = ["trending_bullish", "trending_bearish", "sideways", "high_volatility", "low_volatility", "expiry_day",
        "gap_up", "gap_down", "reversal", "abnormal"]


def classify(day: date, bars: list[Bar], prev_close: float | None, vix_open: float | None,
             vix_close: float | None, expiries: list[str], r: MarketConditionRules) -> list[str]:
    if not bars:
        return []
    o, c = bars[0].open, bars[-1].close
    hi, lo = max(b.high for b in bars), min(b.low for b in bars)
    pct = lambda x: x / o * 100   # noqa: E731
    rng, move = pct(hi - lo), pct(c - o)
    tags = []
    upper_third = c >= lo + (hi - lo) * 2 / 3
    lower_third = c <= lo + (hi - lo) / 3
    if move >= r.trend_move_pct and upper_third:
        tags.append("trending_bullish")
    elif move <= -r.trend_move_pct and lower_third:
        tags.append("trending_bearish")
    elif rng < r.sideways_range_pct:
        tags.append("sideways")
    if vix_open is not None:
        if vix_open >= r.high_vix:
            tags.append("high_volatility")
        elif vix_open <= r.low_vix:
            tags.append("low_volatility")
    if day.isoformat() in expiries:
        tags.append("expiry_day")
    if prev_close:
        gap = (o / prev_close - 1) * 100
        if gap >= r.gap_pct:
            tags.append("gap_up")
        elif gap <= -r.gap_pct:
            tags.append("gap_down")
    if (pct(hi - o) >= r.reversal_pct and c < o) or (pct(o - lo) >= r.reversal_pct and c > o):
        tags.append("reversal")
    vix_jump = vix_open and vix_close and abs(vix_close / vix_open - 1) * 100 >= r.abnormal_vix_change_pct
    if rng >= r.abnormal_range_pct or vix_jump:
        tags.append("abnormal")
    return tags
