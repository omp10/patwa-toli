"""Broker-independent interface (SOW 13). Strategy code only sees these types.

Each broker (Angel One, Zerodha, Dhan, Upstox) implements MarketDataAdapter and
normalizes its data into the dataclasses below. There is deliberately NO
order-placement method: paper trading never needs live order permissions (13.4).
"""
from abc import ABC, abstractmethod
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Literal

Kind = Literal["INDEX", "FUT", "CE", "PE", "EQ"]
Interval = Literal["1m", "3m", "5m", "10m", "15m", "30m", "1h", "4h"]


@dataclass(frozen=True)
class Instrument:
    token: str
    symbol: str          # broker trading symbol, e.g. NIFTY26DEC2424000CE
    name: str            # underlying / company short name, e.g. NIFTY, RELIANCE
    exchange: str        # NSE / NFO
    kind: Kind
    expiry: date | None
    strike: float | None
    lot_size: int
    tick_size: float


@dataclass(frozen=True)
class DepthLevel:
    price: float
    qty: int
    orders: int = 0


@dataclass(frozen=True)
class Tick:
    token: str
    ts: datetime                 # exchange timestamp (UTC-aware)
    ltp: float
    source: str
    volume: int | None = None
    oi: int | None = None
    bid: float | None = None
    ask: float | None = None
    bid_qty: int | None = None
    ask_qty: int | None = None
    open: float | None = None
    high: float | None = None
    low: float | None = None
    prev_close: float | None = None
    avg_price: float | None = None
    total_buy_qty: float | None = None
    total_sell_qty: float | None = None
    depth_bids: tuple[DepthLevel, ...] = field(default_factory=tuple)
    depth_asks: tuple[DepthLevel, ...] = field(default_factory=tuple)
    seq: int | None = None


@dataclass(frozen=True)
class Bar:
    ts: datetime
    open: float
    high: float
    low: float
    close: float
    volume: int
    oi: int | None = None


@dataclass(frozen=True)
class OptionGreeks:
    expiry: date
    strike: float
    side: Literal["CE", "PE"]
    delta: float
    gamma: float
    theta: float
    vega: float
    iv: float


class MarketDataAdapter(ABC):
    name: str

    @property
    def conn(self) -> "ConnectionStats":
        """Live-stream connection state (connects, drops, last error) for the delay monitor."""
        if "_conn" not in self.__dict__:
            from app.monitoring.latency import ConnectionStats
            self.__dict__["_conn"] = ConnectionStats()
        return self.__dict__["_conn"]

    @abstractmethod
    async def connect(self) -> None: ...

    @abstractmethod
    async def close(self) -> None: ...

    @abstractmethod
    async def instruments(self) -> list[Instrument]:
        """Current instrument master: lot sizes, tick sizes, expiries come from here, never hardcoded."""

    @abstractmethod
    async def history(self, inst: Instrument, interval: Interval, start: datetime, end: datetime) -> list[Bar]: ...

    @abstractmethod
    async def snapshot(self, insts: list[Instrument]) -> list[Tick]:
        """One-shot full quote (LTP, OHLC, volume, OI, depth) for many instruments."""

    async def option_greeks(self, underlying: str, expiry: date) -> list[OptionGreeks]:
        """Broker-supplied Greeks, if available. Otherwise Phase 3 computes them locally."""
        raise NotImplementedError

    @abstractmethod
    def stream(self, insts: list[Instrument]) -> AsyncIterator[Tick]:
        """Live ticks; implementations handle reconnection, heartbeats and rate limits."""
