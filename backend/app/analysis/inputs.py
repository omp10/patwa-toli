"""Everything the ten parameters need, as plain data. Loaded from Redis/DB by loader.py,
built directly in tests and backtests. Modules never do I/O."""
from dataclasses import dataclass, field
from datetime import date, datetime


@dataclass(frozen=True)
class ContractQuote:
    token: str
    symbol: str
    strike: float
    side: str               # CE / PE
    expiry: date
    lot_size: int
    ltp: float | None
    bid: float | None
    ask: float | None
    bid_qty: int | None
    ask_qty: int | None
    volume: int | None
    oi: int | None
    iv: float | None        # percent
    delta: float | None
    gamma: float | None
    theta: float | None     # per day
    vega: float | None      # per vol point


@dataclass(frozen=True)
class StockInput:
    name: str
    weight: float | None    # index weight %, None if unknown
    ltp: float | None
    prev_close: float | None
    vwap: float | None
    close: float | None     # active-TF candle close (for VWAP comparison)
    wma_fast: float | None
    wma_slow: float | None
    rel_volume: float | None


@dataclass
class AnalysisInputs:
    now: datetime
    timeframe: str
    spot: float | None
    strike_step: float | None
    expiry: date | None
    # option chain: current and `interval` ago, keyed by (strike, side)
    chain: dict[tuple[float, str], ContractQuote] = field(default_factory=dict)
    chain_prev: dict[tuple[float, str], ContractQuote] = field(default_factory=dict)
    chain_ts: datetime | None = None
    chain_prev_ts: datetime | None = None
    atm_iv: float | None = None                # percent
    atm_iv_then: float | None = None           # percent, iv_trend_minutes ago
    # futures over the OI interval
    fut_price_change: float | None = None
    fut_oi_change: float | None = None
    # VIX
    vix: float | None = None
    vix_prev_close: float | None = None
    vix_window_change_pct: float | None = None
    # NIFTY realized vol (decimal) on a reference timeframe
    realized_vol: float | None = None
    # indicator snapshots (dicts as published by the candle worker)
    nifty: dict | None = None                  # active TF
    future: dict | None = None                 # active TF
    mtf: dict | None = None
    stocks: list[StockInput] = field(default_factory=list)
    data_blocked: bool = False                 # data-quality layer says no new entries
