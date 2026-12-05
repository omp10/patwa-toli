"""Paper trading API (SOW 3.5, 10.7): state, trades with full audit trail, risk events, kill switch."""
import json

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from redis.asyncio import Redis
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import current_user, require_role
from app.core.redis import get_redis
from app.db.models import PaperOrder, PaperTrade, RiskEvent, Role, TradeEvent, User
from app.db.session import SessionLocal, get_db
from app.trading.service import COMMANDS_KEY, KILL_KEY, STATE_KEY, record_kill_switch

router = APIRouter(prefix="/api/trading", tags=["trading"], dependencies=[Depends(current_user)])
operator = require_role(Role.admin, Role.operator)


def _trade(t: PaperTrade) -> dict:
    return {k: getattr(t, k) for k in (
        "id", "decision_id", "status", "symbol", "side", "direction", "expiry", "strike", "lot_size", "initial_qty",
        "qty_open", "signal_price", "entry_price", "entry_ts", "initial_stop", "stop_loss", "target1", "target2",
        "exit_price", "exit_ts", "exit_reason", "gross_pnl", "charges", "realized_pnl", "sizing",
        "strategy_version")}


@router.get("/state")
async def state(r: Redis = Depends(get_redis)):
    raw = await r.get(STATE_KEY)
    out = json.loads(raw) if raw else {"open_positions": [], "stale": True}
    ks = await r.get(KILL_KEY)   # read live so the switch shows even if the trader is down
    out["kill_switch"] = json.loads(ks) if ks else {"active": False}
    return out


@router.get("/trades")
async def trades(status: str | None = None, limit: int = Query(50, le=500), db: AsyncSession = Depends(get_db)):
    q = select(PaperTrade).order_by(PaperTrade.entry_ts.desc()).limit(limit)
    if status:
        q = q.where(PaperTrade.status == status.upper())
    return [_trade(t) for t in (await db.execute(q)).scalars().all()]


@router.get("/trades/{trade_id}")
async def trade(trade_id: str, db: AsyncSession = Depends(get_db)):
    t = await db.get(PaperTrade, trade_id)
    if not t:
        raise HTTPException(404, "Trade not found")
    orders = (await db.execute(select(PaperOrder).where(PaperOrder.trade_id == trade_id)
                               .order_by(PaperOrder.ts))).scalars().all()
    events = (await db.execute(select(TradeEvent).where(TradeEvent.trade_id == trade_id)
                               .order_by(TradeEvent.id))).scalars().all()
    return {**_trade(t), "state": t.state,
            "orders": [{k: getattr(o, k) for k in ("id", "ts", "side", "purpose", "requested_qty", "filled_qty",
                                                   "avg_price", "status", "reject_reason", "slippage", "costs",
                                                   "quote", "latency_ms")} for o in orders],
            "events": [{"ts": e.ts, "event": e.event, "detail": e.detail} for e in events]}


@router.get("/orders")
async def orders(limit: int = Query(50, le=500), db: AsyncSession = Depends(get_db)):
    """Includes rejected orders that never became trades."""
    rows = (await db.execute(select(PaperOrder).order_by(PaperOrder.ts.desc()).limit(limit))).scalars().all()
    return [{k: getattr(o, k) for k in ("id", "trade_id", "decision_id", "ts", "symbol", "side", "purpose",
                                        "requested_qty", "filled_qty", "avg_price", "status", "reject_reason",
                                        "slippage")} for o in rows]


@router.get("/risk-events")
async def risk_events(limit: int = Query(50, le=500), db: AsyncSession = Depends(get_db)):
    rows = (await db.execute(select(RiskEvent).order_by(RiskEvent.ts.desc()).limit(limit))).scalars().all()
    return [{"ts": e.ts, "rule": e.rule, "action": e.action, "detail": e.detail, "decision_id": e.decision_id,
             "user_id": e.user_id} for e in rows]


class KillSwitchIn(BaseModel):
    active: bool
    reason: str = Field(min_length=3, max_length=300)


@router.post("/kill-switch")
async def kill_switch(body: KillSwitchIn, user: User = Depends(operator), r: Redis = Depends(get_redis)):
    changed = await record_kill_switch(r, SessionLocal, body.active, body.reason, user.id)
    if changed and body.active:
        await r.lpush(COMMANDS_KEY, json.dumps({"cmd": "kill_procedure", "reason": body.reason}))
    return {"changed": changed, **json.loads(await r.get(KILL_KEY))}


@router.post("/trades/{trade_id}/close")
async def close_trade(trade_id: str, user: User = Depends(operator), r: Redis = Depends(get_redis),
                      db: AsyncSession = Depends(get_db)):
    t = await db.get(PaperTrade, trade_id)
    if not t or t.status != "OPEN":
        raise HTTPException(404, "No open trade with that id")
    await r.lpush(COMMANDS_KEY, json.dumps({"cmd": "close", "trade_id": trade_id, "user_id": user.id}))
    return {"queued": True}
