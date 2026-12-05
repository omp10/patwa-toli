"""Rebuilds option-chain history from the broker's 1-minute option candles, so backtests can use real
option prices instead of synthetic ones.

    python -m app.validation.option_history --days 10 --strikes 10

Limits, stated in every backtest that uses these rows (source='<broker>_history'):
- Brokers only serve history for contracts still listed, so days whose nearest weekly expiry has
  already expired are skipped (the market-data worker records those chains live from now on).
- A candle has no bid/ask, depth or OI. Bid/ask are modeled as close +/- half of --spread-pct, depth
  is left empty, OI is unknown (liquidity is then judged on volume only), volume is the day's
  cumulative volume to match live quotes.
- IV and Greeks are implied locally from the candle close and the NIFTY close of the same minute.
- Each row is stamped at the candle's close (ts + 59s), so a decision never sees a price early.
"""
import argparse
import asyncio
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone

from sqlalchemy import delete

from app.brokers.base import Bar, Instrument, MarketDataAdapter
from app.db.models import OptionChainSnapshot
from app.greeks.chain import GreeksParams, years_to_expiry
from app.greeks.model import greeks, implied_vol
from app.marketdata.clock import IST
from app.marketdata.store import MarketStore
from app.marketdata.universe import strike_step

FFILL_MINUTES = 5          # carry a strike's last close forward this long when it did not trade


@dataclass
class Plan:
    days: list[date]
    covered: dict[date, date] = field(default_factory=dict)          # day -> expiry used
    skipped: dict[date, str] = field(default_factory=dict)
    needed: dict[str, tuple[Instrument, set[date]]] = field(default_factory=dict)   # token -> (inst, days)


def trading_days(end: date, n: int) -> list[date]:
    out, d = [], end
    while len(out) < n:
        if d.weekday() < 5:
            out.append(d)
        d -= timedelta(days=1)
    return sorted(out)


def plan(options: list[Instrument], spot_by_day: dict[date, tuple[float, float]], days: list[date],
         strikes: int) -> Plan:
    """For each day: the nearest listed expiry on/after it and the strikes the day's NIFTY range touched."""
    p = Plan(days)
    by_exp: dict[date, list[Instrument]] = defaultdict(list)
    for i in options:
        by_exp[i.expiry].append(i)
    expiries = sorted(by_exp)
    for d in days:
        if d not in spot_by_day:
            p.skipped[d] = "no NIFTY history (holiday?)"
            continue
        exp = next((e for e in expiries if e >= d), None)
        if exp is None:
            p.skipped[d] = "no listed expiry"
            continue
        # the day's true nearest weekly expiry may have expired and left the master: then the first
        # listed one is further out than a week; trading it would not match what the live system did
        if (exp - d).days > 7:
            p.skipped[d] = f"its weekly expiry is no longer listed (nearest listed: {exp})"
            continue
        near = by_exp[exp]
        step = strike_step([i.strike for i in near])
        lo_s, hi_s = spot_by_day[d]
        lo = round(lo_s / step) * step - strikes * step
        hi = round(hi_s / step) * step + strikes * step
        p.covered[d] = exp
        for i in near:
            if lo <= i.strike <= hi:
                p.needed.setdefault(i.token, (i, set()))[1].add(d)
    return p


def chain_rows(inst: Instrument, bars: list[Bar], spot_at: dict[datetime, float], spread_pct: float,
               rate: float, source: str, every_min: int = 1) -> list[dict]:
    """One row per session minute (every `every_min`) from the option's bars, forward-filling short gaps."""
    rows = []
    by_min = {b.ts.astimezone(timezone.utc).replace(second=0, microsecond=0): b for b in bars}
    cum: dict[date, int] = defaultdict(int)
    last: tuple[datetime, float] | None = None
    tick = inst.tick_size or 0.05
    for t in sorted(spot_at):
        lt = t.astimezone(IST)
        b = by_min.get(t)
        if b is not None:
            cum[lt.date()] += b.volume or 0
            last = (t, b.close)
        if (lt.hour * 60 + lt.minute - 555) % every_min:
            continue
        if last is None or (t - last[0]) > timedelta(minutes=FFILL_MINUTES) or \
                last[0].astimezone(IST).date() != lt.date():
            continue
        close = last[1]
        if close <= 0:
            continue
        half = max(tick, round(close * spread_pct / 100 / 2 / tick) * tick)
        spot = spot_at[t]
        close_ts = t + timedelta(seconds=59)
        T = max(years_to_expiry(inst.expiry, close_ts.astimezone(IST)), 1 / (365 * 24 * 12))
        iv = implied_vol(inst.kind, close, spot, inst.strike, T, rate)
        g = greeks(inst.kind, spot, inst.strike, T, rate, iv) if iv else None
        rows.append(dict(ts=close_ts, expiry=inst.expiry.isoformat(), strike=inst.strike, side=inst.kind,
                         ltp=round(close, 2), bid=round(max(close - half, tick), 2), ask=round(close + half, 2),
                         bid_qty=None, ask_qty=None, volume=cum[lt.date()], oi=None, oi_change=None,
                         iv=round(iv * 100, 2) if iv else None,
                         delta=g.delta if g else None, gamma=g.gamma if g else None,
                         theta=g.theta if g else None, vega=g.vega if g else None,
                         greeks_source="local", source=source))
    return rows


async def backfill(adapter: MarketDataAdapter, sessions, days: int = 10, strikes: int = 10, spread_pct: float = 0.5,
                   every_min: int = 1, today: date | None = None, log=print) -> dict:
    source = f"{adapter.name}_history"
    today = today or datetime.now(IST).date()
    await adapter.connect()
    try:
        insts = await adapter.instruments()
        idx = next(i for i in insts if i.kind == "INDEX" and i.name == "NIFTY")
        options = [i for i in insts if i.kind in ("CE", "PE") and i.expiry and i.name == "NIFTY"]
        window = trading_days(today - timedelta(days=1), days)
        start = datetime.combine(window[0], datetime.min.time(), tzinfo=IST).replace(hour=9, minute=15)
        end = datetime.combine(window[-1], datetime.min.time(), tzinfo=IST).replace(hour=15, minute=30)
        nifty = await adapter.history(idx, "1m", start, end)
        spot_at = {b.ts.astimezone(timezone.utc).replace(second=0, microsecond=0): b.close for b in nifty}
        rng: dict[date, tuple[float, float]] = {}
        for b in nifty:
            d = b.ts.astimezone(IST).date()
            lo, hi = rng.get(d, (b.low, b.high))
            rng[d] = (min(lo, b.low), max(hi, b.high))
        p = plan(options, rng, window, strikes)
        for d, why in p.skipped.items():
            log(f"  skip {d}: {why}")
        log(f"{len(p.covered)} session(s) covered, {len(p.needed)} option contract(s) to fetch")
        rate = GreeksParams().risk_free_rate
        async with sessions() as db:       # a rerun replaces the covered sessions completely
            for d in p.covered:
                lo = datetime.combine(d, datetime.min.time(), tzinfo=IST)
                await db.execute(delete(OptionChainSnapshot).where(
                    OptionChainSnapshot.source == source, OptionChainSnapshot.ts >= lo,
                    OptionChainSnapshot.ts < lo + timedelta(days=1)))
            await db.commit()
        n = 0
        for k, (inst, need_days) in enumerate(sorted(p.needed.values(), key=lambda x: (x[0].expiry, x[0].strike, x[0].kind))):
            d0, d1 = min(need_days), max(need_days)
            s = datetime.combine(d0, datetime.min.time(), tzinfo=IST).replace(hour=9, minute=15)
            e = datetime.combine(d1, datetime.min.time(), tzinfo=IST).replace(hour=15, minute=30)
            bars = await adapter.history(inst, "1m", s, e)
            mins = {t: v for t, v in spot_at.items() if t.astimezone(IST).date() in need_days}
            rows = chain_rows(inst, bars, mins, spread_pct, rate, source, every_min)
            async with sessions() as db:
                for i in range(0, len(rows), 1500):     # stays under the 32,767-parameter limit
                    await db.execute(MarketStore._insert(db, OptionChainSnapshot).values(rows[i:i + 1500])
                                     .on_conflict_do_nothing())
                await db.commit()
            n += len(rows)
            if (k + 1) % 20 == 0:
                log(f"  {k + 1}/{len(p.needed)} contracts, {n} rows")
        return {"source": source, "rows": n, "contracts": len(p.needed),
                "sessions": {d.isoformat(): e.isoformat() for d, e in p.covered.items()},
                "skipped": {d.isoformat(): why for d, why in p.skipped.items()}}
    finally:
        await adapter.close()


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--days", type=int, default=10, help="trading sessions back from yesterday")
    ap.add_argument("--strikes", type=int, default=10, help="strikes each side of the day's NIFTY range")
    ap.add_argument("--spread-pct", type=float, default=0.5, help="modeled bid/ask spread, %% of price")
    ap.add_argument("--every-min", type=int, default=1)
    a = ap.parse_args()

    from app.brokers.registry import make_adapter
    from app.core.config import get_settings
    from app.db.session import SessionLocal
    s = get_settings()
    if s.broker == "mock":
        raise SystemExit("refusing: BROKER=mock has no real history (use app.backtest.synthetic for test chains)")
    res = asyncio.run(backfill(make_adapter(s), SessionLocal, a.days, a.strikes, a.spread_pct, a.every_min))
    print(f"wrote {res['rows']} rows for {res['contracts']} contracts; sessions: {', '.join(res['sessions']) or 'none'}")


if __name__ == "__main__":
    main()
