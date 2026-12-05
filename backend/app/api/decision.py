import json

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel
from redis.asyncio import Redis
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.analysis.service import DECISION_KEY
from app.api.deps import current_user
from app.core.redis import get_redis
from app.db.models import Decision
from app.db.session import SessionLocal, get_db
from app.decision.replay import replay

router = APIRouter(prefix="/api/decision", tags=["decision"], dependencies=[Depends(current_user)])


@router.get("/latest")
async def latest(r: Redis = Depends(get_redis)):
    """Most recent decision; trigger 'refresh' means provisional (intrabar), never an entry."""
    raw = await r.get(DECISION_KEY)
    return json.loads(raw) if raw else None


@router.get("/history")
async def history(limit: int = Query(50, le=500), only_entries: bool = False, db: AsyncSession = Depends(get_db)):
    """Confirmed (candle-close) decisions."""
    q = select(Decision).order_by(Decision.ts.desc()).limit(limit)
    if only_entries:
        q = q.where(Decision.entry_permitted.is_(True))
    rows = (await db.execute(q)).scalars().all()
    return [{"id": d.id, "ts": d.ts, "timeframe": d.timeframe, "condition": d.condition, "direction": d.direction,
             "classification": d.classification, "bullish_score": d.bullish_score,
             "bearish_score": d.bearish_score, "contract": d.contract_symbol, "contract_score": d.contract_score,
             "entry_permitted": d.entry_permitted, "no_trade_reason": d.no_trade_reason,
             "reasons": d.detail.get("reasons", []), "strategy_version": d.strategy_version} for d in rows]


@router.get("/{decision_id}")
async def one(decision_id: str, db: AsyncSession = Depends(get_db)):
    """Full record for reproducing a decision (SOW 14.5)."""
    d = await db.get(Decision, decision_id)
    return d.detail | {"analysis_run_id": d.analysis_run_id, "config_version_id": d.config_version_id} if d else None


class ReplayIn(BaseModel):
    config_version_id: int | None = None
    overrides: dict = {}


@router.post("/{decision_id}/replay")
async def replay_decision(decision_id: str, body: ReplayIn | None = None):
    """Re-run a stored decision from its stored inputs (SOW 14.5). With another config version or
    overrides it shows what that configuration would have decided."""
    body = body or ReplayIn()
    try:
        return await replay(SessionLocal, decision_id, body.config_version_id, body.overrides)
    except LookupError as e:
        raise HTTPException(404, str(e))
    except ValueError as e:
        raise HTTPException(400, str(e))
