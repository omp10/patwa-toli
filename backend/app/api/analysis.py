import json

from fastapi import APIRouter, Depends, Query
from redis.asyncio import Redis
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.analysis.service import LATEST_KEY
from app.api.deps import current_user
from app.core.redis import get_redis
from app.db.models import AnalysisRun
from app.db.session import get_db

router = APIRouter(prefix="/api/analysis", tags=["analysis"], dependencies=[Depends(current_user)])


def _chosen(selections: dict, side: str) -> str | None:
    chosen = (selections.get(side) or {}).get("chosen")
    return chosen["quote"]["symbol"] if chosen else None


@router.get("/latest")
async def latest(r: Redis = Depends(get_redis)):
    raw = await r.get(LATEST_KEY)
    return json.loads(raw) if raw else None


@router.get("/history")
async def history(limit: int = Query(50, le=500), db: AsyncSession = Depends(get_db)):
    rows = (await db.execute(select(AnalysisRun).order_by(AnalysisRun.ts.desc()).limit(limit))).scalars().all()
    return [{"id": a.id, "ts": a.ts, "timeframe": a.timeframe, "trigger": a.trigger, "flags": a.flags,
             "readings": {k: {"available": v["available"], "bullish": v["bullish"], "bearish": v["bearish"]}
                          for k, v in a.readings.items()},
             "call": _chosen(a.selections, "CE"), "put": _chosen(a.selections, "PE")}
            for a in rows]
