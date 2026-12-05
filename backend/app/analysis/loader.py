"""Gathers AnalysisInputs from Redis (live state) and Postgres (history)."""
import json
from datetime import date, datetime, timedelta, timezone

from redis.asyncio import Redis
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.analysis.inputs import AnalysisInputs, ContractQuote, StockInput
from app.candles.service import IND_KEY, MTF_KEY
from app.db.models import Candle, OptionChainSnapshot
from app.marketdata.constituents import load_constituents
from app.marketdata.store import ATM_IV_KEY, CHAIN_META_KEY, HEALTH_KEY, TICK_KEY, UNIVERSE_KEY
from app.strategy.config import StrategyConfig


def _utc(ts: datetime) -> datetime:
    return ts if ts.tzinfo else ts.replace(tzinfo=timezone.utc)


class InputLoader:
    def __init__(self, redis: Redis, sessions: async_sessionmaker[AsyncSession], cfg: StrategyConfig):
        self.r, self.sessions, self.cfg = redis, sessions, cfg

    async def _json(self, key: str):
        raw = await self.r.get(key)
        return json.loads(raw) if raw else None

    async def _chain_at(self, s: AsyncSession, expiry: str, at_or_before: datetime | None):
        q = select(func.max(OptionChainSnapshot.ts)).where(OptionChainSnapshot.expiry == expiry)
        if at_or_before is not None:
            q = q.where(OptionChainSnapshot.ts <= at_or_before)
        ts = (await s.execute(q)).scalar()
        if ts is None:
            return None, []
        rows = (await s.execute(select(OptionChainSnapshot).where(OptionChainSnapshot.expiry == expiry,
                                                                  OptionChainSnapshot.ts == ts))).scalars().all()
        return _utc(ts), rows

    async def _change(self, s: AsyncSession, symbol: str, minutes: int):
        """(price change, OI change, % price change) between the latest 1m candle and `minutes` earlier."""
        last = (await s.execute(select(Candle).where(Candle.symbol == symbol, Candle.timeframe == "1m")
                                .order_by(Candle.ts.desc()).limit(1))).scalar_one_or_none()
        if not last:
            return None, None, None
        then = (await s.execute(select(Candle).where(Candle.symbol == symbol, Candle.timeframe == "1m",
                                                     Candle.ts <= _utc(last.ts) - timedelta(minutes=minutes))
                                .order_by(Candle.ts.desc()).limit(1))).scalar_one_or_none()
        if not then:
            return None, None, None
        d_oi = (last.oi - then.oi) if last.oi is not None and then.oi is not None else None
        return last.close - then.close, d_oi, (last.close / then.close - 1) * 100 if then.close else None

    async def load(self, timeframe: str, now: datetime | None = None) -> AnalysisInputs:
        now = now or datetime.now(timezone.utc)
        cfg = self.cfg
        u = await self._json(UNIVERSE_KEY)
        if not u:
            return AnalysisInputs(now=now, timeframe=timeframe, spot=None, strike_step=None, expiry=None)
        nifty_tick = await self._json(TICK_KEY.format(u["index"]["token"]))
        expiry = date.fromisoformat(u["expiry"])
        x = AnalysisInputs(now=now, timeframe=timeframe, spot=nifty_tick["ltp"] if nifty_tick else None,
                           strike_step=u["strike_step"], expiry=expiry)

        meta_by_key = {(o["strike"], o["side"]): o for o in u["options"]}
        lot = u["options"][0]["lot_size"] if u["options"] else 1

        def quote(row) -> ContractQuote:
            m = meta_by_key.get((row.strike, row.side), {})
            return ContractQuote(m.get("token", ""), m.get("symbol", f"NIFTY {row.strike:.0f} {row.side}"),
                                 row.strike, row.side, expiry, m.get("lot_size", lot), row.ltp, row.bid, row.ask,
                                 row.bid_qty, row.ask_qty, row.volume, row.oi, row.iv, row.delta, row.gamma,
                                 row.theta, row.vega)

        async with self.sessions() as s:
            x.chain_ts, rows = await self._chain_at(s, expiry.isoformat(), None)
            x.chain = {(r.strike, r.side): quote(r) for r in rows}
            if x.chain_ts:
                x.chain_prev_ts, prev = await self._chain_at(
                    s, expiry.isoformat(), x.chain_ts - timedelta(minutes=cfg.analysis.oi.interval_minutes))
                x.chain_prev = {(r.strike, r.side): quote(r) for r in prev}
            if u.get("future"):
                x.fut_price_change, x.fut_oi_change, _ = await self._change(
                    s, u["future"]["symbol"], cfg.analysis.oi.interval_minutes)
            if u.get("vix"):
                _, _, x.vix_window_change_pct = await self._change(
                    s, u["vix"]["symbol"], cfg.analysis.vix.spike_window_minutes)

        meta = await self._json(CHAIN_META_KEY)
        x.atm_iv = meta.get("atm_iv") if meta else None
        cutoff = now - timedelta(minutes=cfg.contract.iv_trend_minutes)
        for raw in await self.r.lrange(ATM_IV_KEY, 0, 999):  # newest first
            e = json.loads(raw)
            if datetime.fromisoformat(e["ts"]) <= cutoff and e.get("expiry") == expiry.isoformat():
                x.atm_iv_then = e["iv"]
                break

        if u.get("vix"):
            vt = await self._json(TICK_KEY.format(u["vix"]["token"]))
            if vt:
                x.vix, x.vix_prev_close = vt["ltp"], vt.get("prev_close")
        rv = await self._json(IND_KEY.format("nifty", "5m"))
        x.realized_vol = rv.get("realized_vol") if rv else None
        x.nifty = await self._json(IND_KEY.format("nifty", timeframe))
        x.future = await self._json(IND_KEY.format("future", timeframe))
        x.mtf = await self._json(MTF_KEY)

        weights = {c.symbol: c.weight for c in load_constituents()}
        for st in u.get("stocks", []):
            t = await self._json(TICK_KEY.format(st["token"]))
            ind = await self._json(IND_KEY.format(st["name"], timeframe)) or {}
            x.stocks.append(StockInput(st["name"], weights.get(st["name"]), t["ltp"] if t else None,
                                       t.get("prev_close") if t else None, ind.get("vwap"), ind.get("close"),
                                       ind.get("wma_fast"), ind.get("wma_slow"), ind.get("rel_volume")))
        health = await self._json(HEALTH_KEY)
        x.data_blocked = bool(health and health.get("entries_blocked"))
        return x
