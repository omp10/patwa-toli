import json

from fastapi import APIRouter, Depends, HTTPException, Query
from redis.asyncio import Redis
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import current_user
from app.candles.builder import TIMEFRAMES
from app.candles.service import IND_KEY, MTF_KEY, CandleService
from app.core.redis import get_redis
from app.db.models import Candle, IndicatorSnapshotRow
from app.db.session import get_db
from app.marketdata.store import UNIVERSE_KEY

router = APIRouter(prefix="/api", tags=["indicators"], dependencies=[Depends(current_user)])
TF = Query("10m", pattern="^(" + "|".join(TIMEFRAMES) + ")$")


async def _symbol(r: Redis, key: str) -> str:
    raw = await r.get(UNIVERSE_KEY)
    if not raw:
        raise HTTPException(503, "market-data worker has not published a universe yet")
    for _token, (k, symbol) in CandleService.tracked_from_universe(json.loads(raw)).items():
        if k == key:
            return symbol
    raise HTTPException(404, f"unknown instrument key {key!r}")


@router.get("/candles/{key}")
async def candles(key: str, tf: str = TF, limit: int = Query(300, le=2000),
                  r: Redis = Depends(get_redis), db: AsyncSession = Depends(get_db)):
    symbol = await _symbol(r, key)
    rows = (await db.execute(select(Candle).where(Candle.symbol == symbol, Candle.timeframe == tf)
                             .order_by(Candle.ts.desc()).limit(limit))).scalars().all()
    return [{"ts": c.ts, "open": c.open, "high": c.high, "low": c.low, "close": c.close, "volume": c.volume}
            for c in reversed(rows)]


@router.get("/indicators/{key}")
async def latest(key: str, tf: str = TF, r: Redis = Depends(get_redis)):
    raw = await r.get(IND_KEY.format(key, tf))
    return json.loads(raw) if raw else None


@router.get("/indicators/{key}/history")
async def history(key: str, tf: str = TF, limit: int = Query(300, le=2000), db: AsyncSession = Depends(get_db)):
    rows = (await db.execute(select(IndicatorSnapshotRow)
                             .where(IndicatorSnapshotRow.key == key, IndicatorSnapshotRow.timeframe == tf)
                             .order_by(IndicatorSnapshotRow.ts.desc()).limit(limit))).scalars().all()
    return [x.values for x in reversed(rows)]


@router.get("/mtf")
async def mtf(r: Redis = Depends(get_redis)):
    raw = await r.get(MTF_KEY)
    return json.loads(raw) if raw else None
