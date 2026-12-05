"""Synthetic option-chain history for MOCK mode only (python -m app.backtest.synthetic --days 5).

Real backtests need recorded or purchased chains. This prices a chain every N minutes from the
stored NIFTY and VIX 1m history with the mock broker's Black-Scholes smile, so the whole backtest
pipeline can be exercised end to end. Rows are tagged source='synthetic' and results say so.
"""
import argparse
import asyncio
import math
import random
from datetime import date, datetime, timedelta, timezone

from sqlalchemy import delete, select

from app.brokers.mock import MOCK_RATE
from app.core.config import get_settings
from app.db.models import Candle, OptionChainSnapshot
from app.db.session import SessionLocal
from app.greeks.chain import years_to_expiry
from app.greeks.model import greeks, price
from app.marketdata.clock import IST
from app.marketdata.store import MarketStore


def weekly_expiry(d: date) -> date:
    return d + timedelta(days=(1 - d.weekday()) % 7)        # Tuesday, as in the mock broker


def chain_rows(ts: datetime, spot: float, vix: float, strikes_each_side: int, step: float, rng: random.Random,
               oi: dict) -> list[dict]:
    exp = weekly_expiry(ts.astimezone(IST).date())
    T = max(years_to_expiry(exp, ts.astimezone(IST)), 1 / (365 * 24 * 12))
    atm = round(spot / step) * step
    rows = []
    for k in range(-strikes_each_side, strikes_each_side + 1):
        strike = atm + k * step
        m = math.log(strike / spot)
        sigma = vix / 100 * (1 + 4 * m * m - 0.5 * m)
        for side in ("CE", "PE"):
            ltp = round(max(price(side, spot, strike, T, MOCK_RATE, sigma), 0.05), 2)
            spread = max(0.05, round(ltp * 0.002, 2))
            g = greeks(side, spot, strike, T, MOCK_RATE, sigma)
            key = (exp, strike, side)
            oi[key] = max(0, oi.get(key, rng.randint(200_000, 3_000_000)) + rng.randint(-60_000, 60_000))
            rows.append(dict(ts=ts, expiry=exp.isoformat(), strike=strike, side=side, ltp=ltp,
                             bid=round(max(ltp - spread / 2, 0.05), 2), ask=round(ltp + spread / 2, 2),
                             bid_qty=rng.randint(750, 15000), ask_qty=rng.randint(750, 15000),
                             volume=rng.randint(10_000, 2_000_000), oi=oi[key], oi_change=None, iv=round(sigma * 100, 2),
                             delta=g.delta, gamma=g.gamma, theta=g.theta, vega=g.vega, greeks_source="local",
                             source="synthetic"))
    return rows


async def seed(days: int, every_min: int, strikes_each_side: int, step: float, index: str, vix_sym: str) -> int:
    since = datetime.now(timezone.utc) - timedelta(days=days)
    async with SessionLocal() as s:
        q = lambda sym: select(Candle.ts, Candle.close).where(Candle.symbol == sym, Candle.timeframe == "1m",  # noqa: E731
                                                            Candle.ts >= since).order_by(Candle.ts)
        nifty = [(t if t.tzinfo else t.replace(tzinfo=timezone.utc), c) for t, c in (await s.execute(q(index))).all()]
        vix = {t if t.tzinfo else t.replace(tzinfo=timezone.utc): c for t, c in (await s.execute(q(vix_sym))).all()}
        await s.execute(delete(OptionChainSnapshot).where(OptionChainSnapshot.source == "synthetic",
                                                          OptionChainSnapshot.ts >= since))
        await s.commit()
    rng, oi, batch, n, last_vix = random.Random(11), {}, [], 0, 13.5
    for t, close in nifty:
        if t.second or t.microsecond:
            continue
        lt = t.astimezone(IST)
        if (lt.hour * 60 + lt.minute - 555) % every_min:
            continue
        last_vix = vix.get(t, last_vix)
        batch += chain_rows(t + timedelta(minutes=1) - timedelta(seconds=1), close, last_vix, strikes_each_side,
                            step, rng, oi)
        if len(batch) >= 1500:          # 19 columns x 1500 rows stays under the 32,767-parameter limit
            n += await _save(batch)
            batch = []
    return n + (await _save(batch) if batch else 0)


async def _save(rows: list[dict]) -> int:
    async with SessionLocal() as s:
        await s.execute(MarketStore._insert(s, OptionChainSnapshot).values(rows).on_conflict_do_nothing())
        await s.commit()
    return len(rows)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--days", type=int, default=10)
    ap.add_argument("--every-min", type=int, default=1)
    ap.add_argument("--strikes", type=int, default=10)
    ap.add_argument("--step", type=float, default=50)
    ap.add_argument("--index", default="Nifty 50")
    ap.add_argument("--vix", default="India VIX")
    a = ap.parse_args()
    if get_settings().broker != "mock":
        raise SystemExit("refusing: synthetic chains are only for BROKER=mock")
    n = asyncio.run(seed(a.days, a.every_min, a.strikes, a.step, a.index, a.vix))
    print(f"wrote {n} synthetic option-chain rows")


if __name__ == "__main__":
    main()
