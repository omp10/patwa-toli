"""Performance dashboard (SOW 11.8) with the filters of SOW 11.9."""
from datetime import date, datetime, time, timezone

from fastapi import APIRouter, Depends, Query
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import current_user
from app.db.models import Decision, PaperTrade
from app.db.session import SessionLocal, get_db
from app.marketdata.clock import IST
from app.performance.metrics import compute, expiry_type
from app.strategy.store import active_config

router = APIRouter(prefix="/api/performance", tags=["performance"], dependencies=[Depends(current_user)])


def _utc(x: datetime) -> datetime:
    return x if x.tzinfo else x.replace(tzinfo=timezone.utc)


def _bounds(d_from: date | None, d_to: date | None):
    lo = datetime.combine(d_from, time.min, tzinfo=IST).astimezone(timezone.utc) if d_from else None
    hi = datetime.combine(d_to, time.max, tzinfo=IST).astimezone(timezone.utc) if d_to else None
    return lo, hi


@router.get("")
async def performance(
    db: AsyncSession = Depends(get_db),
    date_from: date | None = Query(None, alias="from"), date_to: date | None = Query(None, alias="to"),
    direction: str | None = None, classification: str | None = None, timeframe: str | None = None,
    condition: str | None = None, strategy_version: str | None = None, exit_reason: str | None = None,
    expiry: str | None = Query(None, description="weekly / monthly"),
):
    lo, hi = _bounds(date_from, date_to)
    q = select(PaperTrade, Decision.classification, Decision.timeframe, Decision.condition) \
        .outerjoin(Decision, Decision.id == PaperTrade.decision_id).where(PaperTrade.status == "CLOSED")
    sq = select(func.count()).select_from(Decision).where(Decision.condition.in_(["BULLISH", "BEARISH"]))
    if lo:
        q, sq = q.where(PaperTrade.exit_ts >= lo), sq.where(Decision.ts >= lo)
    if hi:
        q, sq = q.where(PaperTrade.exit_ts <= hi), sq.where(Decision.ts <= hi)
    if direction:
        q, sq = q.where(PaperTrade.direction == direction), sq.where(Decision.direction == direction)
    if classification:
        q, sq = q.where(Decision.classification == classification), sq.where(Decision.classification == classification)
    if timeframe:
        q, sq = q.where(Decision.timeframe == timeframe), sq.where(Decision.timeframe == timeframe)
    if condition:
        q, sq = q.where(Decision.condition == condition), sq.where(Decision.condition == condition)
    if strategy_version:
        q = q.where(PaperTrade.strategy_version == strategy_version)
        sq = sq.where(Decision.strategy_version == strategy_version)
    if exit_reason:
        q = q.where(PaperTrade.exit_reason == exit_reason)
    trades = []
    for t, cls, tf, cond in (await db.execute(q)).all():
        if expiry and expiry_type(t.expiry) != expiry:
            continue
        trades.append({"id": t.id, "symbol": t.symbol, "entry_ts": _utc(t.entry_ts), "exit_ts": _utc(t.exit_ts),
                       "realized_pnl": t.realized_pnl, "gross_pnl": t.gross_pnl, "charges": t.charges,
                       "direction": t.direction, "exit_reason": t.exit_reason, "expiry": t.expiry,
                       "classification": cls, "timeframe": tf, "condition": cond,
                       "strategy_version": t.strategy_version,
                       "initial_risk": (t.entry_price - t.initial_stop) * t.initial_qty or None})
    signals = None if (exit_reason or expiry) else (await db.execute(sq)).scalar()
    _, cfg = await active_config(SessionLocal)
    out = compute(trades, cfg.risk.capital, signals)
    return out


@router.get("/filters")
async def filters(db: AsyncSession = Depends(get_db)):
    """Values present in the data, for the filter dropdowns."""
    async def distinct(col):
        return [x for x in (await db.execute(select(col).distinct())).scalars().all() if x]
    return {"direction": ["CALL", "PUT"], "classification": await distinct(Decision.classification),
            "timeframe": await distinct(Decision.timeframe), "condition": await distinct(Decision.condition),
            "strategy_version": await distinct(PaperTrade.strategy_version),
            "exit_reason": await distinct(PaperTrade.exit_reason), "expiry": ["weekly", "monthly"]}
