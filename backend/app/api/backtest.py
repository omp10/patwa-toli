"""Backtesting API (SOW 12.2, 12.5)."""

from datetime import date

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field, model_validator
from redis.asyncio import Redis
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import current_user, require_role
from app.backtest.service import QUEUE, effective_config
from app.candles.builder import TIMEFRAMES
from app.core.redis import get_redis
from app.db.models import AuditLog, BacktestRun, BacktestTrade, Candle, OptionChainSnapshot, Role, User
from app.db.session import SessionLocal, get_db
from app.strategy.store import diff

router = APIRouter(prefix="/api/backtests", tags=["backtest"], dependencies=[Depends(current_user)])
operator = require_role(Role.admin, Role.operator)


class BacktestIn(BaseModel):
    name: str = Field("Backtest", max_length=200)
    date_from: date = Field(alias="from")
    date_to: date = Field(alias="to")
    timeframes: list[str] | None = None
    strategy_version_id: int | None = None
    overrides: dict = {}          # partial strategy config: thresholds, weights, contract, risk, execution...
    oos_pct: float = Field(30, ge=0, le=90)
    wf_sessions: int = Field(5, ge=0, le=250)
    allow_synthetic: bool = True

    @model_validator(mode="after")
    def check(self):
        if self.date_to < self.date_from:
            raise ValueError("'to' is before 'from'")
        bad = [t for t in self.timeframes or [] if t not in TIMEFRAMES]
        if bad:
            raise ValueError(f"unknown timeframes: {bad}")
        return self


def _brief(r: BacktestRun) -> dict:
    res = r.results or {}
    return {"id": r.id, "name": r.name, "created_at": r.created_at, "status": r.status, "progress": r.progress,
            "params": r.params, "config_version_id": r.config_version_id, "strategy_version": r.config.get("version"),
            "error": r.error, "started_at": r.started_at, "finished_at": r.finished_at,
            "comparison": res.get("comparison"), "warnings": res.get("warnings")}


@router.post("", status_code=201)
async def create(body: BacktestIn, user: User = Depends(operator), r: Redis = Depends(get_redis),
                 db: AsyncSession = Depends(get_db)):
    try:
        vid, cfg = await effective_config(SessionLocal, body.strategy_version_id, body.overrides)
    except ValueError as e:
        raise HTTPException(400, str(e))
    _, active = await effective_config(SessionLocal, body.strategy_version_id, {})
    params = {"from": body.date_from.isoformat(), "to": body.date_to.isoformat(),
              "timeframes": body.timeframes or cfg.backtest.timeframes, "oos_pct": body.oos_pct,
              "wf_sessions": body.wf_sessions, "allow_synthetic": body.allow_synthetic,
              "overrides": body.overrides,
              "override_changes": diff(active.model_dump(mode="json"), cfg.model_dump(mode="json"))}
    run = BacktestRun(name=body.name, user_id=user.id, params=params, config=cfg.model_dump(mode="json"),
                      config_version_id=vid, status="queued")
    db.add(run)
    await db.flush()
    db.add(AuditLog(user_id=user.id, action="backtest_started", detail={"run_id": run.id, **params}))
    await db.commit()
    await r.rpush(QUEUE, run.id)
    return _brief(run)


@router.get("")
async def runs(limit: int = Query(50, le=200), db: AsyncSession = Depends(get_db)):
    rows = (await db.execute(select(BacktestRun).order_by(BacktestRun.created_at.desc()).limit(limit))).scalars().all()
    return [_brief(r) for r in rows]


@router.get("/coverage")
async def coverage(db: AsyncSession = Depends(get_db)):
    """Which sessions have NIFTY history and option-chain history (and from what source)."""
    day = func.date(Candle.ts)
    candles = (await db.execute(select(day, func.count()).where(Candle.timeframe == "1m",
                                                                Candle.symbol == "Nifty 50").group_by(day))).all()
    cday = func.date(OptionChainSnapshot.ts)
    chains = (await db.execute(select(cday, OptionChainSnapshot.source, func.count(func.distinct(OptionChainSnapshot.ts)))
                               .group_by(cday, OptionChainSnapshot.source))).all()
    out: dict[str, dict] = {}
    for d, n in candles:
        out.setdefault(str(d), {"nifty_minutes": 0, "chain_snapshots": {}})["nifty_minutes"] = n
    for d, src, n in chains:
        out.setdefault(str(d), {"nifty_minutes": 0, "chain_snapshots": {}})["chain_snapshots"][src] = n
    return [{"date": k, **v} for k, v in sorted(out.items(), reverse=True)]


@router.get("/{run_id}")
async def one(run_id: str, db: AsyncSession = Depends(get_db)):
    r = await db.get(BacktestRun, run_id)
    if not r:
        raise HTTPException(404, "Backtest not found")
    return {**_brief(r), "config": r.config, "results": r.results}


@router.get("/{run_id}/trades")
async def trades(run_id: str, timeframe: str | None = None, limit: int = Query(500, le=5000),
                 db: AsyncSession = Depends(get_db)):
    q = select(BacktestTrade).where(BacktestTrade.run_id == run_id).order_by(BacktestTrade.entry_ts).limit(limit)
    if timeframe:
        q = q.where(BacktestTrade.timeframe == timeframe)
    cols = [c.name for c in BacktestTrade.__table__.columns if c.name != "run_id"]
    return [{c: getattr(t, c) for c in cols} for t in (await db.execute(q)).scalars().all()]


@router.post("/{run_id}/cancel")
async def cancel(run_id: str, user: User = Depends(operator), db: AsyncSession = Depends(get_db)):
    r = await db.get(BacktestRun, run_id)
    if not r or r.status not in ("queued", "running"):
        raise HTTPException(400, "Only queued or running backtests can be cancelled")
    r.status = "cancelled" if r.status == "queued" else "cancelling"
    await db.commit()
    return {"status": r.status}


@router.delete("/{run_id}")
async def remove(run_id: str, user: User = Depends(require_role(Role.admin)), db: AsyncSession = Depends(get_db)):
    r = await db.get(BacktestRun, run_id)
    if not r:
        raise HTTPException(404, "Backtest not found")
    if r.status in ("running", "cancelling"):
        raise HTTPException(400, "Cancel it first")
    await db.execute(delete(BacktestTrade).where(BacktestTrade.run_id == run_id))
    await db.delete(r)
    db.add(AuditLog(user_id=user.id, action="backtest_deleted", detail={"run_id": run_id, "name": r.name}))
    await db.commit()
    return {"ok": True}


