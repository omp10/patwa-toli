from fastapi import APIRouter, Depends
from redis.asyncio import Redis
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import current_user
from app.core.redis import get_redis
from app.db.models import DataQualityEvent, OptionChainSnapshot
from app.db.session import get_db
from app.marketdata.store import HEALTH_KEY, QUALITY_KEY, TICK_KEY, UNIVERSE_KEY

router = APIRouter(prefix="/api/market", tags=["market"], dependencies=[Depends(current_user)])


async def _json(r: Redis, key: str):
    import json
    raw = await r.get(key)
    return json.loads(raw) if raw else None


@router.get("/status")
async def status(r: Redis = Depends(get_redis)):
    health = await _json(r, HEALTH_KEY)
    return {"health": health, "issues": await _json(r, QUALITY_KEY) or [],
            "worker_running": health is not None}


@router.get("/overview")
async def overview(r: Redis = Depends(get_redis)):
    """Every reading carries its source and timestamp (SOW 4.6)."""
    u = await _json(r, UNIVERSE_KEY)
    if not u:
        return {"universe": None}
    tokens = {k: (u[src] or {}).get("token") for k, src in (("nifty", "index"), ("vix", "vix"), ("future", "future"))}
    out = {k: await _json(r, TICK_KEY.format(v)) if v else None for k, v in tokens.items()}
    out["stocks"] = [await _json(r, TICK_KEY.format(s["token"])) for s in u["stocks"]]
    out["universe"] = {k: u[k] for k in ("broker", "atm", "strike_step", "expiry", "expiries")}
    return out


@router.get("/chain")
async def chain(db: AsyncSession = Depends(get_db)):
    latest = (await db.execute(select(func.max(OptionChainSnapshot.ts)))).scalar()
    if latest is None:
        return {"ts": None, "rows": []}
    rows = (await db.execute(select(OptionChainSnapshot).where(OptionChainSnapshot.ts == latest)
                             .order_by(OptionChainSnapshot.strike, OptionChainSnapshot.side))).scalars().all()
    return {"ts": latest, "rows": [{c.name: getattr(x, c.name) for c in OptionChainSnapshot.__table__.columns}
                                   for x in rows]}


@router.get("/quality-events")
async def quality_events(limit: int = 100, db: AsyncSession = Depends(get_db)):
    rows = (await db.execute(select(DataQualityEvent).order_by(DataQualityEvent.ts.desc())
                             .limit(min(limit, 500)))).scalars().all()
    return [{"ts": e.ts, "kind": e.kind, "severity": e.severity, "token": e.token, "detail": e.detail}
            for e in rows]
