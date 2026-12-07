"""Synthetic broker for development and tests, used when no broker credentials are set.

Prices are a random walk; this is NOT market data and must never feed a real decision.
"""
import asyncio
import math
import random
from collections.abc import AsyncIterator
from datetime import date, datetime, timedelta, timezone

from app.brokers.base import Bar, DepthLevel, Instrument, Interval, MarketDataAdapter, OptionGreeks, Tick
from app.greeks.chain import years_to_expiry
from app.greeks.model import price as bs_price
from app.marketdata.clock import IST

MOCK_RATE = 0.065

_MINUTES = {"1m": 1, "3m": 3, "5m": 5, "10m": 10, "15m": 15, "30m": 30, "1h": 60, "4h": 240}


def _next_weekday(d: date, weekday: int) -> date:
    return d + timedelta(days=(weekday - d.weekday()) % 7)


class MockAdapter(MarketDataAdapter):
    name = "mock"

    def __init__(self, seed: int = 7, spot: float = 24000.0, tick_interval: float = 0.5,
                 constituents: list[str] | None = None, today: date | None = None):
        self.rng = random.Random(seed)
        self.spot = spot
        self.vix = 13.5
        self.tick_interval = tick_interval
        self.constituents = constituents or ["RELIANCE", "HDFCBANK", "ICICIBANK", "INFY", "TCS"]
        self.today = today or datetime.now(timezone.utc).date()
        self._prices: dict[str, float] = {}
        self._insts: list[Instrument] = []
        self._cum: dict[str, int] = {}

    async def connect(self) -> None:
        pass

    async def close(self) -> None:
        pass

    async def instruments(self) -> list[Instrument]:
        if self._insts:
            return self._insts
        out = [
            Instrument("99926000", "Nifty 50", "NIFTY", "NSE", "INDEX", None, None, 1, 0.05),
            Instrument("99926017", "India VIX", "INDIA VIX", "NSE", "INDEX", None, None, 1, 0.0025),
        ]
        expiries = [_next_weekday(self.today, 1) + timedelta(weeks=w) for w in range(3)]  # Tuesdays
        fut_exp = expiries[-1]
        out.append(Instrument("50001", f"NIFTY{fut_exp:%d%b%y}FUT".upper(), "NIFTY", "NFO", "FUT",
                              fut_exp, None, 75, 0.1))
        tok = 60000
        atm = round(self.spot / 50) * 50
        for exp in expiries:
            for k in range(-30, 31):
                strike = atm + 50 * k
                for side in ("CE", "PE"):
                    tok += 1
                    out.append(Instrument(str(tok), f"NIFTY{exp:%d%b%y}{int(strike)}{side}".upper(), "NIFTY",
                                          "NFO", side, exp, float(strike), 75, 0.05))
        for i, sym in enumerate(self.constituents):
            out.append(Instrument(str(1000 + i), f"{sym}-EQ", sym, "NSE", "EQ", None, None, 1, 0.05))
        self._insts = out
        return out

    # --- pricing -------------------------------------------------------------
    def _price(self, inst: Instrument) -> float:
        if inst.kind == "INDEX":
            return self.vix if inst.name == "INDIA VIX" else self.spot
        if inst.kind == "FUT":
            return self.spot * 1.004
        if inst.kind == "EQ":
            p = self._prices.setdefault(inst.token, self.rng.uniform(500, 3500))
            return p
        # options: Black-Scholes at a simple smile around VIX
        assert inst.strike is not None and inst.expiry is not None
        T = years_to_expiry(inst.expiry, datetime.now(IST))
        return round(max(bs_price(inst.kind, self.spot, inst.strike, T, MOCK_RATE,
                                  self.smile_vol(inst.strike)), 0.05), 2)

    def smile_vol(self, strike: float) -> float:
        m = math.log(strike / self.spot)
        return self.vix / 100 * (1 + 4 * m * m - 0.5 * m)

    def _step(self) -> None:
        self.spot *= 1 + self.rng.gauss(0, 0.0004)
        self.vix = max(8.0, self.vix * (1 + self.rng.gauss(0, 0.002)))
        for k in self._prices:
            self._prices[k] *= 1 + self.rng.gauss(0, 0.0006)

    def _tick(self, inst: Instrument, ts: datetime) -> Tick:
        ltp = round(self._price(inst), 2)
        spread = max(inst.tick_size, round(ltp * 0.001, 2)) if inst.kind in ("CE", "PE", "FUT", "EQ") else None
        oi = self.rng.randint(50_000, 5_000_000) if inst.kind in ("CE", "PE", "FUT") else None
        bid = round(ltp - spread / 2, 2) if spread else None
        ask = round(ltp + spread / 2, 2) if spread else None
        return Tick(
            token=inst.token, ts=ts, ltp=ltp, source=self.name,
            volume=self._cum_volume(inst),
            oi=oi, bid=bid, ask=ask,
            bid_qty=self.rng.randint(75, 7500) if bid else None,
            ask_qty=self.rng.randint(75, 7500) if ask else None,
            open=ltp, high=ltp, low=ltp, prev_close=ltp,
            depth_bids=(DepthLevel(bid, 750),) if bid else (),
            depth_asks=(DepthLevel(ask, 750),) if ask else (),
        )

    def _cum_volume(self, inst: Instrument) -> int | None:
        if inst.kind == "INDEX":
            return None  # indices have no traded volume
        v = self._cum.get(inst.token, 0) + self.rng.randint(0, 5_000)
        self._cum[inst.token] = v
        return v

    # --- adapter API ---------------------------------------------------------
    async def history(self, inst: Instrument, interval: Interval, start: datetime, end: datetime) -> list[Bar]:
        """Session-aligned bars only (09:15-15:30 IST, weekdays), like a real broker's history,
        so repeated backfills hit the same timestamps instead of piling up shifted copies."""
        step = timedelta(minutes=_MINUTES[interval])
        price = self._price(inst)
        bars, t = [], start.replace(second=0, microsecond=0)
        if t < start:
            t += timedelta(minutes=1)
        while t < end:
            lt = t.astimezone(IST)
            m = lt.hour * 60 + lt.minute
            if lt.weekday() >= 5 or not (9 * 60 + 15 <= m < 15 * 60 + 30) or (m - (9 * 60 + 15)) % _MINUTES[interval]:
                t += timedelta(minutes=1)
                continue
            o = price
            c = o * (1 + self.rng.gauss(0, 0.0008))
            hi, lo = max(o, c) * (1 + abs(self.rng.gauss(0, 0.0003))), min(o, c) * (1 - abs(self.rng.gauss(0, 0.0003)))
            bars.append(Bar(t, round(o, 2), round(hi, 2), round(lo, 2), round(c, 2), self.rng.randint(1000, 50000)))
            price, t = c, t + step
        return bars

    async def snapshot(self, insts: list[Instrument]) -> list[Tick]:
        now = datetime.now(timezone.utc)
        return [self._tick(i, now) for i in insts]

    async def option_greeks(self, underlying: str, expiry: date) -> list[OptionGreeks]:
        return []  # mock leaves Greeks to the local calculator (Phase 3)

    async def stream(self, insts: list[Instrument]) -> AsyncIterator[Tick]:
        if not self.conn.connected:
            self.conn.up()
        while True:
            self._step()
            now = datetime.now(timezone.utc)
            for inst in insts:
                yield self._tick(inst, now)
            await asyncio.sleep(self.tick_interval)
