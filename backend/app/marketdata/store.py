"""Persistence: latest state in Redis (fast, for dashboard + engines), history in Postgres."""
import json
from dataclasses import asdict
from datetime import datetime, timezone

from redis.asyncio import Redis
from sqlalchemy.dialects import postgresql, sqlite
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.brokers.base import Bar, Instrument, OptionGreeks, Tick
from app.db.models import Candle, DataQualityEvent, OptionChainSnapshot
from app.marketdata.validator import Issue

TICK_KEY = "md:tick:{}"
TICK_CHANNEL = "md:ticks"
HEALTH_KEY = "md:health"
QUALITY_KEY = "md:quality"
UNIVERSE_KEY = "md:universe"
CHAIN_META_KEY = "md:chain_meta"
PINNED_KEY = "md:pinned"   # set of option tokens with open paper positions
ATM_IV_KEY = "md:atm_iv"   # list of {"ts","iv"}, newest first


def _json_default(o):
    if isinstance(o, datetime):
        return o.isoformat()
    if hasattr(o, "isoformat"):
        return o.isoformat()
    raise TypeError(type(o))


def dumps(o) -> str:
    return json.dumps(o, default=_json_default)


class MarketStore:
    def __init__(self, redis: Redis, sessions: async_sessionmaker[AsyncSession]):
        self.r = redis
        self.sessions = sessions

    # ---- Redis: live state ---------------------------------------------------
    async def put_tick(self, t: Tick, inst: Instrument | None) -> None:
        d = asdict(t)
        d["symbol"] = inst.symbol if inst else None
        d["kind"] = inst.kind if inst else None
        d["received_at"] = datetime.now(timezone.utc)
        payload = dumps(d)
        pipe = self.r.pipeline()
        pipe.set(TICK_KEY.format(t.token), payload)
        pipe.publish(TICK_CHANNEL, payload)
        await pipe.execute()

    async def get_tick(self, token: str) -> dict | None:
        raw = await self.r.get(TICK_KEY.format(token))
        return json.loads(raw) if raw else None

    async def put_health(self, health: dict) -> None:
        await self.r.set(HEALTH_KEY, dumps(health))

    async def put_quality(self, issues: list[Issue]) -> None:
        await self.r.set(QUALITY_KEY, dumps([i.to_dict() for i in issues]))

    async def put_universe(self, summary: dict) -> None:
        await self.r.set(UNIVERSE_KEY, dumps(summary))

    async def get_json(self, key: str):
        raw = await self.r.get(key)
        return json.loads(raw) if raw else None

    # ---- Postgres: history ---------------------------------------------------
    @staticmethod
    def _insert(session: AsyncSession, model):
        return (postgresql.insert if session.bind.dialect.name == "postgresql" else sqlite.insert)(model)

    async def save_candles(self, inst: Instrument, timeframe: str, bars: list[Bar], source: str) -> int:
        if not bars:
            return 0
        rows = [dict(symbol=inst.symbol, timeframe=timeframe, ts=b.ts, open=b.open, high=b.high, low=b.low,
                     close=b.close, volume=b.volume, oi=b.oi, source=source) for b in bars]
        async with self.sessions() as s:
            for i in range(0, len(rows), 1000):
                stmt = self._insert(s, Candle).values(rows[i:i + 1000]).on_conflict_do_nothing()
                await s.execute(stmt)
            await s.commit()
        return len(rows)

    async def save_chain(self, ts: datetime, options: list[tuple[Instrument, Tick]],
                         greeks: dict[tuple[float, str], OptionGreeks], oi_base: dict[str, int],
                         greeks_source: dict[tuple[float, str], str] | None = None) -> int:
        rows = []
        for inst, t in options:
            g = greeks.get((inst.strike, inst.kind))
            rows.append(dict(
                ts=ts, expiry=inst.expiry.isoformat(), strike=inst.strike, side=inst.kind,
                ltp=t.ltp, bid=t.bid, ask=t.ask, bid_qty=t.bid_qty, ask_qty=t.ask_qty, volume=t.volume, oi=t.oi,
                oi_change=(t.oi - oi_base[inst.token]) if t.oi is not None and inst.token in oi_base else None,
                iv=g.iv if g else None, delta=g.delta if g else None, gamma=g.gamma if g else None,
                theta=g.theta if g else None, vega=g.vega if g else None,
                greeks_source=(greeks_source or {}).get((inst.strike, inst.kind)) if g else None,
                source=t.source,
            ))
        if not rows:
            return 0
        async with self.sessions() as s:
            await s.execute(self._insert(s, OptionChainSnapshot).values(rows).on_conflict_do_nothing())
            await s.commit()
        return len(rows)

    async def log_issues(self, issues: list[Issue]) -> None:
        if not issues:
            return
        async with self.sessions() as s:
            s.add_all(DataQualityEvent(ts=i.ts, kind=i.kind, severity=i.severity, token=i.token, detail=i.detail)
                      for i in issues)
            await s.commit()
