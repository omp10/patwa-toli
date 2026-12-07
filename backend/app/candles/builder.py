"""Tick -> 1m candles -> 3/5/10/15/30m, 1h and 4h candles, aligned to the NSE session (09:15 IST).

Only COMPLETED candles are emitted (SOW 5 P10, 7): a bar is closed when a tick from a
later minute arrives, or when the clock passes its end plus a grace period. Ticks for an
already-closed minute are dropped and counted, never used to rewrite history.
"""
from dataclasses import dataclass, replace
from datetime import datetime, timedelta, timezone

from app.brokers.base import Bar
from app.marketdata.clock import IST

SESSION_OPEN_MIN = 9 * 60 + 15
SESSION_CLOSE_MIN = 15 * 60 + 30
TIMEFRAMES = {"1m": 1, "3m": 3, "5m": 5, "10m": 10, "15m": 15, "30m": 30, "1h": 60, "4h": 240}
SESSION_MINUTES = SESSION_CLOSE_MIN - SESSION_OPEN_MIN  # 375


def bars_per_session(tf: str) -> int:
    return -(-SESSION_MINUTES // TIMEFRAMES[tf])  # the last bucket of the day may be short (e.g. 15:15-15:30)


def warmup_sessions(tf: str, bars_needed: int) -> int:
    """Trading sessions of history that give `bars_needed` completed bars on `tf`."""
    return -(-bars_needed // bars_per_session(tf))


def warmup_days(tf: str, bars_needed: int, minimum: int = 1) -> int:
    """Calendar days of 1m history that give `bars_needed` bars on `tf` (5 sessions a week, plus slack for holidays)."""
    return max(minimum, warmup_sessions(tf, bars_needed) * 7 // 5 + 3)


def bucket_start(ts: datetime, minutes: int) -> datetime | None:
    """Start of the session-aligned bucket containing ts (UTC result), or None outside the session."""
    t = ts.astimezone(IST)
    m = t.hour * 60 + t.minute
    if not (SESSION_OPEN_MIN <= m < SESSION_CLOSE_MIN):
        return None
    start = SESSION_OPEN_MIN + (m - SESSION_OPEN_MIN) // minutes * minutes
    return t.replace(hour=start // 60, minute=start % 60, second=0, microsecond=0).astimezone(timezone.utc)


def bucket_end(start: datetime, minutes: int) -> datetime:
    """Exclusive end; the last bucket of the day is cut at 15:30."""
    end = start + timedelta(minutes=minutes)
    close = start.astimezone(IST).replace(hour=15, minute=30, second=0, microsecond=0).astimezone(timezone.utc)
    return min(end, close)


@dataclass
class _Open:
    start: datetime
    open: float
    high: float
    low: float
    close: float
    volume: int
    oi: int | None

    def bar(self) -> Bar:
        return Bar(self.start, self.open, self.high, self.low, self.close, self.volume, self.oi)


class MinuteBuilder:
    """Builds 1m bars for one instrument from ticks carrying CUMULATIVE day volume."""

    def __init__(self, grace_s: float = 2.0):
        self.grace = timedelta(seconds=grace_s)
        self.cur: _Open | None = None
        self.last_closed: datetime | None = None
        self.cum_at_bar_start: int | None = None
        self.last_cum: int | None = None
        self.cum_day = None
        self.late_ticks = 0

    def _vol(self, cum: int | None) -> int:
        if cum is None or self.cum_at_bar_start is None:
            return 0
        return max(cum - self.cum_at_bar_start, 0)

    def _close(self) -> Bar:
        assert self.cur
        bar = self.cur.bar()
        self.last_closed = self.cur.start
        self.cum_at_bar_start = self.last_cum
        self.cur = None
        return bar

    def on_tick(self, ts: datetime, price: float, cum_volume: int | None = None, oi: int | None = None) -> list[Bar]:
        start = bucket_start(ts, 1)
        if start is None:
            return []
        day = start.astimezone(IST).date()
        if day != self.cum_day:  # new session: cumulative volume resets
            self.cum_day, self.cum_at_bar_start, self.last_cum = day, None, None
        if self.last_closed and start <= self.last_closed:
            self.late_ticks += 1
            return []
        out = []
        if self.cur and start > self.cur.start:
            out.append(self._close())
        if cum_volume is not None:
            if self.cum_at_bar_start is None:
                self.cum_at_bar_start = cum_volume  # first tick of the day: count from here
            self.last_cum = cum_volume
        if self.cur is None:
            self.cur = _Open(start, price, price, price, price, 0, oi)
        else:
            c = self.cur
            c.high, c.low, c.close = max(c.high, price), min(c.low, price), price
            if oi is not None:
                c.oi = oi
        self.cur.volume = self._vol(self.last_cum)
        return out

    def flush(self, now: datetime) -> list[Bar]:
        if self.cur and now >= self.cur.start + timedelta(minutes=1) + self.grace:
            return [self._close()]
        return []


class Resampler:
    """Combines completed 1m bars into one higher timeframe."""

    def __init__(self, minutes: int, grace_s: float = 2.0):
        self.n = minutes
        self.grace = timedelta(seconds=grace_s)
        self.cur: _Open | None = None

    def _emit(self) -> Bar:
        assert self.cur
        b, self.cur = self.cur.bar(), None
        return b

    def on_bar(self, b: Bar) -> list[Bar]:
        start = bucket_start(b.ts, self.n)
        if start is None:
            return []
        out = []
        if self.cur and start != self.cur.start:
            if start < self.cur.start:
                return []  # out of order; ignore
            out.append(self._emit())
        if self.cur is None:
            self.cur = _Open(start, b.open, b.high, b.low, b.close, b.volume, b.oi)
        else:
            c = self.cur
            c.high, c.low, c.close, c.volume = max(c.high, b.high), min(c.low, b.low), b.close, c.volume + b.volume
            if b.oi is not None:
                c.oi = b.oi
        if b.ts + timedelta(minutes=1) >= bucket_end(start, self.n):  # final minute of bucket arrived
            out.append(self._emit())
        return out

    def flush(self, now: datetime) -> list[Bar]:
        if self.cur and now >= bucket_end(self.cur.start, self.n) + self.grace:
            return [self._emit()]
        return []


class CandleSet:
    """All timeframes for one instrument. Feed ticks (live) or 1m bars (warm-up / backtest)."""

    def __init__(self, timeframes: list[str] | None = None, grace_s: float = 2.0):
        tfs = timeframes or list(TIMEFRAMES)
        self.minute = MinuteBuilder(grace_s)
        self.higher = {tf: Resampler(TIMEFRAMES[tf], grace_s) for tf in tfs if tf != "1m"}
        self.emit_1m = "1m" in tfs

    def _fan(self, minute_bars: list[Bar]) -> list[tuple[str, Bar]]:
        out = []
        for b in minute_bars:
            if self.emit_1m:
                out.append(("1m", b))
            for tf, r in self.higher.items():
                out += [(tf, x) for x in r.on_bar(b)]
        return out

    def on_tick(self, ts, price, cum_volume=None, oi=None) -> list[tuple[str, Bar]]:
        return self._fan(self.minute.on_tick(ts, price, cum_volume, oi))

    def on_minute_bar(self, b: Bar) -> list[tuple[str, Bar]]:
        """Warm-up from stored/broker 1m history."""
        self.minute.last_closed = max(self.minute.last_closed or b.ts, b.ts)
        return self._fan([b])

    def flush(self, now: datetime) -> list[tuple[str, Bar]]:
        out = self._fan(self.minute.flush(now))
        for tf, r in self.higher.items():
            out += [(tf, x) for x in r.flush(now)]
        return out


def ensure_utc(b: Bar) -> Bar:
    return b if b.ts.tzinfo else replace(b, ts=b.ts.replace(tzinfo=timezone.utc))
