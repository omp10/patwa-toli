"""Candle & Indicator Engine worker (SOW 5 P10, 7).

Listens to live ticks from the market-data worker (Redis pub/sub), builds completed candles
on every timeframe, updates indicators, and publishes the multi-timeframe NIFTY view.
Warm-up replays stored 1m history through exactly the same code path.
"""
import asyncio
import json
import logging
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

from redis.asyncio import Redis
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.brokers.base import Bar
from app.candles.builder import TIMEFRAMES, CandleSet, bucket_end
from app.db.models import Candle, IndicatorSnapshotRow
from app.indicators.engine import IndicatorEngine, IndicatorParams, Snapshot
from app.monitoring.latency import ms_since, record
from app.marketdata.store import TICK_CHANNEL, UNIVERSE_KEY, MarketStore
from app.mtf.engine import combine, view

log = logging.getLogger(__name__)
IND_KEY = "ind:{}:{}"
MTF_KEY = "mtf:nifty"
CLOSED_CHANNEL = "ind:closed"
INDEX_KEYS = ("nifty", "future", "vix")


@dataclass
class Tracked:
    key: str
    symbol: str
    candles: CandleSet
    engines: dict[str, IndicatorEngine] = field(default_factory=dict)


class CandleService:
    def __init__(self, redis: Redis, sessions: async_sessionmaker[AsyncSession], params: IndicatorParams,
                 *, active_tf: str = "10m", higher_tf: str = "15m", warmup_days: int = 5,
                 timeframes: list[str] | None = None, index_warmup_days: int | None = None):
        self.r, self.sessions, self.params = redis, sessions, params
        self.active_tf, self.higher_tf = active_tf, higher_tf
        self.warmup_days = warmup_days
        # NIFTY, its future and VIX carry the long timeframes the strategy reads, so they replay more history
        self.index_warmup_days = max(index_warmup_days or warmup_days, warmup_days)
        self.tfs = timeframes or list(TIMEFRAMES)
        self.by_token: dict[str, Tracked] = {}
        self.pending_candles: list[dict] = []
        self.pending_snaps: list[dict] = []

    # ---- setup ---------------------------------------------------------------
    @staticmethod
    def tracked_from_universe(u: dict) -> dict[str, tuple[str, str]]:
        """token -> (key, symbol)"""
        out = {u["index"]["token"]: ("nifty", u["index"]["symbol"])}
        if u.get("future"):
            out[u["future"]["token"]] = ("future", u["future"]["symbol"])
        if u.get("vix"):
            out[u["vix"]["token"]] = ("vix", u["vix"]["symbol"])
        for s in u.get("stocks", []):
            out[s["token"]] = (s["name"], s["symbol"])
        return out

    async def load_universe(self) -> bool:
        raw = await self.r.get(UNIVERSE_KEY)
        if not raw:
            return False
        wanted = self.tracked_from_universe(json.loads(raw))
        for token in list(self.by_token):
            if token not in wanted:
                del self.by_token[token]
        for token, (key, symbol) in wanted.items():
            if token not in self.by_token:
                t = Tracked(key, symbol, CandleSet(self.tfs),
                            {tf: IndicatorEngine(self.params, TIMEFRAMES[tf]) for tf in self.tfs})
                self.by_token[token] = t
                await self.warm_up(t)
        return True

    async def warm_up(self, t: Tracked) -> None:
        days = self.index_warmup_days if t.key in INDEX_KEYS else self.warmup_days
        since = datetime.now(timezone.utc) - timedelta(days=days)
        async with self.sessions() as s:
            rows = (await s.execute(select(Candle).where(Candle.symbol == t.symbol, Candle.timeframe == "1m",
                                                         Candle.ts >= since).order_by(Candle.ts))).scalars().all()
        for c in rows:
            ts = c.ts if c.ts.tzinfo else c.ts.replace(tzinfo=timezone.utc)
            bar = Bar(ts, c.open, c.high, c.low, c.close, c.volume, c.oi)
            for tf, b in t.candles.on_minute_bar(bar):
                self._on_closed(t, tf, b, persist_1m=False)
        # close any bucket whose time has already passed (e.g. history ended at 15:29 yesterday),
        # instead of leaving it open until the next session's first bar
        for tf, b in t.candles.flush(datetime.now(timezone.utc)):
            self._on_closed(t, tf, b, persist_1m=False)
        await self.persist()
        log.info("warm-up %s: %d x 1m bars", t.key, len(rows))

    # ---- core ----------------------------------------------------------------
    def _on_closed(self, t: Tracked, tf: str, b: Bar, persist_1m: bool = True) -> Snapshot:
        snap = t.engines[tf].update(b)
        if tf != "1m" or persist_1m:
            self.pending_candles.append(dict(symbol=t.symbol, timeframe=tf, ts=b.ts, open=b.open, high=b.high,
                                             low=b.low, close=b.close, volume=b.volume, oi=b.oi, source="built"))
        self.pending_snaps.append(dict(key=t.key, timeframe=tf, ts=b.ts, values=snap.to_dict()))
        return snap

    def on_tick(self, msg: dict) -> list[tuple[Tracked, str, Snapshot]]:
        t = self.by_token.get(msg.get("token"))
        if not t:
            return []
        ts = datetime.fromisoformat(msg["ts"])
        out = []
        for tf, b in t.candles.on_tick(ts, float(msg["ltp"]), msg.get("volume"), msg.get("oi")):
            out.append((t, tf, self._on_closed(t, tf, b)))
        return out

    def flush(self, now: datetime | None = None) -> list[tuple[Tracked, str, Snapshot]]:
        now = now or datetime.now(timezone.utc)
        out = []
        for t in self.by_token.values():
            for tf, b in t.candles.flush(now):
                out.append((t, tf, self._on_closed(t, tf, b)))
        return out

    def mtf_state(self):
        idx = next((t for t in self.by_token.values() if t.key == "nifty"), None)
        fut = next((t for t in self.by_token.values() if t.key == "future"), None)
        views = {tf: view(tf, idx.engines[tf].last if idx else None, fut.engines[tf].last if fut else None,
                          self.params.high_rel_volume) for tf in self.tfs}
        return combine(views, self.active_tf, self.higher_tf)

    async def publish(self, closed: list[tuple[Tracked, str, Snapshot]], live: bool = True) -> None:
        if not closed:
            return
        now = datetime.now(timezone.utc)
        # when each NIFTY candle really closed (bucket end), so later stages can measure their delay from it
        # (live closes only: the start-up re-publish of old candles must not look like a delay)
        closed_at = {tf: bucket_end(snap.ts, TIMEFRAMES[tf]).isoformat() for t, tf, snap in closed
                     if t.key == "nifty" and live}
        pipe = self.r.pipeline()
        for t, tf, snap in closed:
            pipe.set(IND_KEY.format(t.key, tf), json.dumps(snap.to_dict()))
        nifty_touched = {tf for t, tf, _ in closed if t.key in ("nifty", "future")}
        if nifty_touched:
            state = self.mtf_state().to_dict()
            pipe.set(MTF_KEY, json.dumps(state))
            pipe.publish(CLOSED_CHANNEL, json.dumps({"timeframes": sorted(nifty_touched), "mtf": state,
                                                 "closed_at": closed_at}))
        await pipe.execute()
        if live and (tf := self.active_tf) in closed_at:
            await record(self.r, "candle", ms_since(datetime.fromisoformat(closed_at[tf]), now))

    async def persist(self) -> None:
        candles, snaps = self.pending_candles, self.pending_snaps
        self.pending_candles, self.pending_snaps = [], []
        if not candles and not snaps:
            return
        async with self.sessions() as s:
            for i in range(0, len(candles), 1000):
                await s.execute(MarketStore._insert(s, Candle).values(candles[i:i + 1000]).on_conflict_do_nothing())
            for i in range(0, len(snaps), 1000):
                await s.execute(MarketStore._insert(s, IndicatorSnapshotRow).values(snaps[i:i + 1000])
                                .on_conflict_do_nothing())
            await s.commit()

    # ---- loops ---------------------------------------------------------------
    async def _ticks(self) -> None:
        pubsub = self.r.pubsub()
        await pubsub.subscribe(TICK_CHANNEL)
        async for m in pubsub.listen():
            if m.get("type") != "message":
                continue
            try:
                await self.publish(self.on_tick(json.loads(m["data"])))
            except Exception:  # noqa: BLE001
                log.exception("tick handling failed")

    async def _housekeeping(self) -> None:
        n = 0
        while True:
            await asyncio.sleep(1)
            try:
                await self.publish(self.flush())
                await self.persist()
                n += 1
                if n % 60 == 0:
                    await self.load_universe()  # picks up re-centring / future rollover
            except Exception:  # noqa: BLE001
                log.exception("housekeeping failed")

    async def run(self) -> None:
        while not await self.load_universe():
            log.info("waiting for market-data universe…")
            await asyncio.sleep(3)
        await self.publish([(t, tf, e.last) for t in self.by_token.values()
                            for tf, e in t.engines.items() if e.last], live=False)
        await asyncio.gather(self._ticks(), self._housekeeping())
