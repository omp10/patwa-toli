"""Incremental (bar-by-bar) indicators. O(1)-ish per bar, deterministic, and identical in
live trading and backtesting. Values for a bar use ONLY that bar and earlier bars."""
from collections import deque
from datetime import date


class SMA:
    def __init__(self, n: int):
        self.n, self.buf, self.total = n, deque(), 0.0

    def update(self, x: float) -> float | None:
        self.buf.append(x)
        self.total += x
        if len(self.buf) > self.n:
            self.total -= self.buf.popleft()
        return self.total / self.n if len(self.buf) == self.n else None

    @property
    def value(self) -> float | None:
        return self.total / self.n if len(self.buf) == self.n else None


class WMA:
    """Linearly weighted: newest bar weight n, oldest weight 1."""

    def __init__(self, n: int):
        self.n, self.buf = n, deque(maxlen=n)
        self.denom = n * (n + 1) / 2

    def update(self, x: float) -> float | None:
        self.buf.append(x)
        if len(self.buf) < self.n:
            return None
        return sum(w * v for w, v in enumerate(self.buf, start=1)) / self.denom


class EMA:
    """Seeded with the SMA of the first n values, then alpha = 2/(n+1)."""

    def __init__(self, n: int):
        self.n, self.alpha = n, 2 / (n + 1)
        self.seed: list[float] = []
        self.value: float | None = None

    def update(self, x: float) -> float | None:
        if self.value is None:
            self.seed.append(x)
            if len(self.seed) == self.n:
                self.value = sum(self.seed) / self.n
            return self.value
        self.value += self.alpha * (x - self.value)
        return self.value


class ATR:
    """Wilder's average true range: the first value is the mean of n true ranges, then
    atr = (atr x (n - 1) + tr) / n. True range includes the gap from the previous close."""

    def __init__(self, n: int):
        self.n = n
        self.prev_close: float | None = None
        self.seed: list[float] = []
        self.value: float | None = None

    def update(self, high: float, low: float, close: float) -> float | None:
        pc = self.prev_close
        tr = high - low if pc is None else max(high - low, abs(high - pc), abs(low - pc))
        self.prev_close = close
        if self.value is None:
            self.seed.append(tr)
            if len(self.seed) == self.n:
                self.value = sum(self.seed) / self.n
            return self.value
        self.value = (self.value * (self.n - 1) + tr) / self.n
        return self.value


class SessionVWAP:
    """Resets every trading day. Uses typical price (H+L+C)/3. None while no volume has traded."""

    def __init__(self):
        self.day: date | None = None
        self.pv = 0.0
        self.v = 0

    def update(self, day: date, high: float, low: float, close: float, volume: int) -> float | None:
        if day != self.day:
            self.day, self.pv, self.v = day, 0.0, 0
        self.pv += (high + low + close) / 3 * volume
        self.v += volume
        return self.pv / self.v if self.v > 0 else None


class RealizedVol:
    """Annualized close-to-close volatility over the last n bars (trading-time basis:
    252 days x 375 session minutes). Overnight gaps are excluded (session reset)."""

    def __init__(self, n: int, bar_minutes: int):
        self.n = n
        self.ann = (252 * 375 / bar_minutes) ** 0.5
        self.buf: deque = deque(maxlen=n)
        self.prev: float | None = None
        self.day: date | None = None

    def update(self, day: date, close: float) -> float | None:
        import math
        if self.prev is not None and day == self.day and close > 0 and self.prev > 0:
            self.buf.append(math.log(close / self.prev) ** 2)
        self.prev, self.day = close, day
        if len(self.buf) < self.n:
            return None
        return (sum(self.buf) / self.n) ** 0.5 * self.ann


class SwingTracker:
    """Fractal pivots with k bars each side. A pivot is only known k bars AFTER it formed,
    so nothing is ever repainted. Tracks the latest unbroken swing high/low."""

    def __init__(self, k: int):
        self.k = k
        self.win: deque = deque(maxlen=2 * k + 1)
        self.swing_high: float | None = None
        self.swing_low: float | None = None
        self.high_broken = True
        self.low_broken = True

    def update(self, high: float, low: float) -> None:
        self.win.append((high, low))
        if len(self.win) < self.win.maxlen:
            return
        mid_h, mid_l = self.win[self.k]
        others = [w for i, w in enumerate(self.win) if i != self.k]
        if all(mid_h > h for h, _ in others):
            self.swing_high, self.high_broken = mid_h, False
        if all(mid_l < lo for _, lo in others):
            self.swing_low, self.low_broken = mid_l, False
