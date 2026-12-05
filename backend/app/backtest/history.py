"""Historical data for backtesting (SOW 12.1), held in memory for one run.

Everything here answers "as of time t" questions and never returns data stamped after t
(SOW 12.4: no look-ahead). A 1m bar stamped `ts` covers [ts, ts+1m) and is usable from ts+1m.
"""
from bisect import bisect_right
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone

import polars as pl
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.brokers.base import Bar
from app.db.models import Candle, OptionChainSnapshot
from app.marketdata.clock import IST

MIN = timedelta(minutes=1)


def utc(ts: datetime) -> datetime:
    return ts if ts.tzinfo else ts.replace(tzinfo=timezone.utc)


@dataclass
class Series:
    """1m bars for one symbol, sorted, session-only, one bar per minute."""
    ts: list[datetime] = field(default_factory=list)
    bars: list[Bar] = field(default_factory=list)

    def last_before(self, t: datetime) -> Bar | None:
        """Latest bar COMPLETED by time t (its minute ended at or before t)."""
        i = bisect_right(self.ts, t - MIN)
        return self.bars[i - 1] if i else None

    def prev_session_close(self, t: datetime) -> float | None:
        day0 = datetime.combine(t.astimezone(IST).date(), datetime.min.time(), tzinfo=IST).astimezone(timezone.utc)
        i = bisect_right(self.ts, day0 - MIN)
        return self.bars[i - 1].close if i else None


@dataclass
class ChainRow:
    strike: float
    side: str
    ltp: float | None
    bid: float | None
    ask: float | None
    bid_qty: int | None
    ask_qty: int | None
    volume: int | None
    oi: int | None
    iv: float | None
    delta: float | None
    gamma: float | None
    theta: float | None
    vega: float | None


@dataclass
class Chains:
    """Option-chain snapshots per expiry: ts -> rows keyed by (strike, side)."""
    by_expiry: dict[str, tuple[list[datetime], list[dict[tuple[float, str], ChainRow]]]] = field(default_factory=dict)
    sources: set[str] = field(default_factory=set)

    def expiries_on(self, d: date) -> list[str]:
        return sorted(e for e in self.by_expiry if e >= d.isoformat())

    def at(self, expiry: str, t: datetime) -> tuple[datetime | None, dict]:
        ts, snaps = self.by_expiry.get(expiry, ([], []))
        i = bisect_right(ts, t)
        return (ts[i - 1], snaps[i - 1]) if i else (None, {})

    def first_at_or_after(self, expiry: str, t: datetime, until: datetime) -> tuple[datetime | None, dict]:
        ts, snaps = self.by_expiry.get(expiry, ([], []))
        i = bisect_right(ts, t - timedelta(microseconds=1))
        return (ts[i], snaps[i]) if i < len(ts) and ts[i] <= until else (None, {})

    def times_between(self, lo: datetime, hi: datetime) -> list[datetime]:
        """All snapshot times in (lo, hi], across expiries, sorted."""
        out = set()
        for ts, _ in self.by_expiry.values():
            out.update(ts[bisect_right(ts, lo):bisect_right(ts, hi)])
        return sorted(out)


def session_minutes(d: date) -> list[datetime]:
    start = datetime(d.year, d.month, d.day, 9, 15, tzinfo=IST).astimezone(timezone.utc)
    return [start + i * MIN for i in range(375)]


def clean_minutes(rows: list[tuple]) -> pl.DataFrame:
    """rows: (symbol, ts, o, h, l, c, v, oi, source). Keeps minute-aligned bars inside 09:15-15:30 IST on
    weekdays, one per (symbol, minute) preferring broker history over bars built from live ticks."""
    schema = {"symbol": pl.Utf8, "ts": pl.Datetime("us", "UTC"), "open": pl.Float64, "high": pl.Float64,
              "low": pl.Float64, "close": pl.Float64, "volume": pl.Int64, "oi": pl.Int64, "source": pl.Utf8}
    rows = [(r[0], r[1] if r[1].tzinfo else r[1].replace(tzinfo=timezone.utc), *r[2:]) for r in rows]
    df = pl.DataFrame(rows, schema=schema, orient="row")
    if df.is_empty():
        return df
    local = pl.col("ts").dt.convert_time_zone("Asia/Kolkata")
    mins = local.dt.hour().cast(pl.Int32) * 60 + local.dt.minute().cast(pl.Int32)
    return (df.filter((pl.col("ts").dt.second() == 0) & (pl.col("ts").dt.microsecond() == 0)
                      & (local.dt.weekday() <= 5) & (mins >= 555) & (mins < 930))
              .with_columns((pl.col("source") == "built").cast(pl.Int8).alias("_built"))
              .sort(["symbol", "ts", "_built"]).unique(["symbol", "ts"], keep="first", maintain_order=True)
              .drop("_built"))


@dataclass
class History:
    series: dict[str, Series]
    chains: Chains
    days: list[date]

    @classmethod
    async def load(cls, sessions: async_sessionmaker[AsyncSession], symbols: list[str], start: date, end: date,
                   warmup_days: int, allow_synthetic: bool = True) -> "History":
        lo = datetime.combine(start - timedelta(days=warmup_days * 7 // 5 + 3), datetime.min.time(), tzinfo=IST)
        hi = datetime.combine(end + timedelta(days=1), datetime.min.time(), tzinfo=IST)
        async with sessions() as s:
            cq = (select(Candle.symbol, Candle.ts, Candle.open, Candle.high, Candle.low, Candle.close, Candle.volume,
                         Candle.oi, Candle.source)
                  .where(Candle.symbol.in_(symbols), Candle.timeframe == "1m", Candle.ts >= lo, Candle.ts < hi))
            if s.bind.dialect.name == "postgresql":   # skip unaligned rows in the database (clean_minutes re-checks)
                cq = cq.where(func.date_trunc("minute", Candle.ts) == Candle.ts)
            rows = (await s.execute(cq)).all()
            q = select(OptionChainSnapshot).where(OptionChainSnapshot.ts >= datetime.combine(
                start, datetime.min.time(), tzinfo=IST), OptionChainSnapshot.ts < hi)
            if not allow_synthetic:
                q = q.where(OptionChainSnapshot.source != "synthetic")
            chain_rows = (await s.execute(q)).scalars().all()
        df = clean_minutes([tuple(r) for r in rows])
        series: dict[str, Series] = defaultdict(Series)
        for r in df.iter_rows(named=True):
            se = series[r["symbol"]]
            ts = utc(r["ts"])
            se.ts.append(ts)
            se.bars.append(Bar(ts, r["open"], r["high"], r["low"], r["close"], r["volume"] or 0, r["oi"]))
        chains = Chains()
        grouped: dict[str, dict[datetime, dict]] = defaultdict(lambda: defaultdict(dict))
        for c in chain_rows:
            grouped[c.expiry][utc(c.ts)][(c.strike, c.side)] = ChainRow(
                c.strike, c.side, c.ltp, c.bid, c.ask, c.bid_qty, c.ask_qty, c.volume, c.oi, c.iv, c.delta,
                c.gamma, c.theta, c.vega)
            chains.sources.add(c.source)
        for exp, by_ts in grouped.items():
            ts_sorted = sorted(by_ts)
            chains.by_expiry[exp] = (ts_sorted, [by_ts[t] for t in ts_sorted])
        days = sorted({t.astimezone(IST).date() for se in series.values() for t in se.ts})
        return cls(dict(series), chains, days)

    def sessions_in(self, start: date, end: date) -> list[date]:
        return [d for d in self.days if start <= d <= end]

    def warmup_sessions(self, start: date, n: int) -> list[date]:
        return [d for d in self.days if d < start][-n:] if n else []
