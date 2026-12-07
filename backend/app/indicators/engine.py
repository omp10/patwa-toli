"""Per-instrument, per-timeframe indicator engine for the EPS parameter (SOW 5 P10, 7)."""
from dataclasses import asdict, dataclass
from datetime import datetime

from app.brokers.base import Bar
from app.indicators.streaming import ATR, EMA, SMA, WMA, RealizedVol, SessionVWAP, SwingTracker
from app.marketdata.clock import IST


@dataclass(frozen=True)
class IndicatorParams:
    wma_fast: int = 3
    wma_slow: int = 10
    ema_trend: int = 50
    volume_sma: int = 20
    swing_k: int = 3
    min_body_pct: float = 0.5          # body / range for a "strong" candle
    max_opposite_wick_pct: float = 0.3  # e.g. upper wick / range for a bullish candle
    high_rel_volume: float = 1.5
    rv_period: int = 30
    atr_period: int = 14

    def bars_needed(self) -> int:
        """Bars before every indicator on a timeframe is ready (`Snapshot.ready`)."""
        return max(self.wma_fast, self.wma_slow, self.ema_trend, self.volume_sma + 1)

@dataclass(frozen=True)
class Snapshot:
    ts: datetime
    open: float
    high: float
    low: float
    close: float
    volume: int
    bars: int
    ready: bool                      # all indicators warmed up
    wma_fast: float | None
    wma_slow: float | None
    ema_trend: float | None
    vwap: float | None
    vol_sma: float | None             # SMA of the PREVIOUS n volumes
    rel_volume: float | None          # volume / vol_sma
    body_pct: float                   # |close-open| / range
    upper_wick_pct: float
    lower_wick_pct: float
    direction: int                    # +1 green, -1 red, 0 doji/flat
    bullish_candle: bool              # strong green body, small upper wick
    bearish_candle: bool
    closes_above_prev_high: bool
    closes_below_prev_low: bool
    swing_high: float | None          # latest confirmed swing levels (before this bar)
    swing_low: float | None
    bos: int                          # +1 close broke swing high, -1 broke swing low, 0 none
    sweep: int                        # +1 swept lows & closed back above (bullish), -1 swept highs (bearish)
    realized_vol: float | None = None  # annualized, decimal (0.12 = 12%)
    atr: float | None = None           # Wilder ATR in price points (not part of `ready`)

    def to_dict(self) -> dict:
        d = asdict(self)
        d["ts"] = self.ts.isoformat()
        return d


class IndicatorEngine:
    def __init__(self, p: IndicatorParams = IndicatorParams(), bar_minutes: int = 1):
        self.p = p
        self.rv = RealizedVol(p.rv_period, bar_minutes)
        self.wf, self.ws, self.ema = WMA(p.wma_fast), WMA(p.wma_slow), EMA(p.ema_trend)
        self.vsma = SMA(p.volume_sma)
        self.vwap = SessionVWAP()
        self.swings = SwingTracker(p.swing_k)
        self.atr = ATR(p.atr_period)
        self.prev: Bar | None = None
        self.n = 0
        self.last: Snapshot | None = None

    def update(self, b: Bar) -> Snapshot:
        p = self.p
        self.n += 1
        wf, ws, ema = self.wf.update(b.close), self.ws.update(b.close), self.ema.update(b.close)
        day = b.ts.astimezone(IST).date()
        vwap = self.vwap.update(day, b.high, b.low, b.close, b.volume)
        rv = self.rv.update(day, b.close)
        atr = self.atr.update(b.high, b.low, b.close)

        prev_vol_sma = self.vsma.value          # excludes this bar
        self.vsma.update(b.volume)
        rel = b.volume / prev_vol_sma if prev_vol_sma else None

        rng = b.high - b.low
        body = abs(b.close - b.open)
        body_pct = body / rng if rng > 0 else 0.0
        up_w = (b.high - max(b.open, b.close)) / rng if rng > 0 else 0.0
        lo_w = (min(b.open, b.close) - b.low) / rng if rng > 0 else 0.0
        direction = 1 if b.close > b.open else -1 if b.close < b.open else 0

        # structure vs swings confirmed BEFORE this bar
        sw = self.swings
        sh, sl = sw.swing_high, sw.swing_low
        bos = sweep = 0
        if sh is not None and not sw.high_broken and b.high > sh:
            if b.close > sh:
                bos, sw.high_broken = 1, True
            else:
                sweep = -1  # took buy-side liquidity, rejected
        if sl is not None and not sw.low_broken and b.low < sl:
            if b.close < sl:
                bos, sw.low_broken = -1, True
            elif sweep == 0:
                sweep = 1   # took sell-side liquidity, rejected
        sw.update(b.high, b.low)

        snap = Snapshot(
            ts=b.ts, open=b.open, high=b.high, low=b.low, close=b.close, volume=b.volume, bars=self.n,
            ready=None not in (wf, ws, ema) and prev_vol_sma is not None,
            wma_fast=wf, wma_slow=ws, ema_trend=ema, vwap=vwap, vol_sma=prev_vol_sma, rel_volume=rel,
            body_pct=round(body_pct, 4), upper_wick_pct=round(up_w, 4), lower_wick_pct=round(lo_w, 4),
            direction=direction,
            bullish_candle=direction == 1 and body_pct >= p.min_body_pct and up_w <= p.max_opposite_wick_pct,
            bearish_candle=direction == -1 and body_pct >= p.min_body_pct and lo_w <= p.max_opposite_wick_pct,
            closes_above_prev_high=self.prev is not None and b.close > self.prev.high,
            closes_below_prev_low=self.prev is not None and b.close < self.prev.low,
            swing_high=sh, swing_low=sl, bos=bos, sweep=sweep, realized_vol=rv,
            atr=round(atr, 4) if atr is not None else None,
        )
        self.prev, self.last = b, snap
        return snap
