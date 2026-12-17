"""Paper trading engine end-to-end on fakeredis + SQLite: decision -> risk -> fill -> manage -> exit."""
import json
from datetime import datetime, timedelta

import fakeredis.aioredis
import pytest
from sqlalchemy import func, select

from app.db.models import AuditLog, PaperOrder, PaperTrade, RiskEvent, TradeEvent
from app.db.session import SessionLocal
from app.marketdata.clock import IST
from app.strategy.config import load_strategy_config
from app.analysis.service import DECISION_GROUP, DECISION_STREAM, ensure_decision_group
from app.trading.service import COMMANDS_KEY, DECISION_CONSUMER, KILL_KEY, TraderService

T0 = datetime(2026, 12, 3, 10, 30, tzinfo=IST)
TOKEN, SYMBOL = "43000", "NIFTY08DEC2624000CE"


class Clock:
    def __init__(self):
        self.t = T0

    def __call__(self):
        return self.t


async def put_quote(r, bid, ask, depth_qty=1000):
    await r.set(f"md:tick:{TOKEN}", json.dumps({
        "token": TOKEN, "ltp": (bid + ask) / 2, "bid": bid, "ask": ask, "bid_qty": depth_qty, "ask_qty": depth_qty,
        "depth_bids": [{"price": bid, "qty": depth_qty}], "depth_asks": [{"price": ask, "qty": depth_qty}],
        "ts": T0.isoformat()}))


def decision(direction="CALL", permitted=True, condition="BULLISH", trigger="close_10m"):
    return {"id": None, "trigger": trigger, "condition": condition, "direction": direction,
            "classification": "A_PLUS", "bullish_score": 88, "bearish_score": 40, "entry_permitted": permitted,
            "flags": [], "params": [],
            "contract": {"quote": {"token": TOKEN, "symbol": SYMBOL, "lot_size": 75, "side": "CE",
                                   "expiry": "2026-12-08", "strike": 24000, "ask": 100.0}}}


async def make_svc(r) -> TraderService:
    await r.set("md:universe", json.dumps({"options": [{"token": TOKEN, "tick_size": 0.05}]}))
    await r.set("md:health", json.dumps({"entries_blocked": False}))
    await put_quote(r, 99.5, 100.0)
    return TraderService(r, SessionLocal, load_strategy_config().model_copy(deep=True), latency=False,
                         clock=Clock())


@pytest.fixture
async def svc(fresh_db):
    yield await make_svc(fakeredis.aioredis.FakeRedis())


async def count(model, *where):
    async with SessionLocal() as s:
        return (await s.execute(select(func.count()).select_from(model).where(*where))).scalar()


async def test_entry_then_stop_loss_exit(svc):
    tid = await svc.on_decision(decision())
    assert tid
    async with SessionLocal() as s:
        t = await s.get(PaperTrade, tid)
    assert t.status == "OPEN" and t.qty_open == 150            # risk budget 5000 -> 2 lots at ~100
    assert t.entry_price == pytest.approx(100.05)               # ask + 1 tick slippage
    assert t.stop_loss == pytest.approx(75.05) and t.charges > 0
    assert await svc.r.sismember("md:pinned", TOKEN)
    assert await count(PaperOrder) == 1
    events = await count(TradeEvent, TradeEvent.trade_id == tid)
    assert events == 5

    await put_quote(svc.r, 74.0, 74.5)
    await svc.manage()
    async with SessionLocal() as s:
        t = await s.get(PaperTrade, tid)
    assert t.status == "CLOSED" and t.exit_reason == "stop_loss" and t.qty_open == 0
    assert t.exit_price == pytest.approx(73.95)
    assert t.realized_pnl == pytest.approx((73.95 - 100.05) * 150 - t.charges, abs=0.02)
    assert not await svc.r.sismember("md:pinned", TOKEN)
    assert svc.positions == {}


async def test_target1_partial_and_breakeven(svc):
    tid = await svc.on_decision(decision())
    await put_quote(svc.r, 140.0, 140.5)
    await svc.manage()
    async with SessionLocal() as s:
        t = await s.get(PaperTrade, tid)
    assert t.status == "OPEN" and t.qty_open == 75 and t.stop_loss >= t.entry_price
    assert t.gross_pnl > 0


async def test_risk_blocks_duplicate_and_records_event(svc):
    assert await svc.on_decision(decision())
    assert await svc.on_decision(decision()) is None
    async with SessionLocal() as s:
        rules = (await s.execute(select(RiskEvent.rule))).scalars().all()
    assert "duplicate_contract" in rules


async def test_no_entry_when_not_permitted_or_outside_window(svc):
    assert await svc.on_decision(decision(permitted=False)) is None
    svc.clock.t = T0.replace(hour=15, minute=10)
    assert await svc.on_decision(decision()) is None
    assert await count(PaperTrade) == 0


async def test_opposite_signal_closes_position(svc):
    tid = await svc.on_decision(decision())
    await svc.on_decision(decision("PUT", permitted=False, condition="BEARISH"))
    async with SessionLocal() as s:
        assert (await s.get(PaperTrade, tid)).exit_reason == "opposite_signal"


async def test_kill_switch_blocks_and_closes_with_audit(svc):
    tid = await svc.on_decision(decision())
    await svc.set_kill_switch(True, "manual test", by="u1")
    assert json.loads(await svc.r.get(KILL_KEY))["active"]
    async with SessionLocal() as s:
        assert (await s.get(PaperTrade, tid)).exit_reason == "kill_switch"
    assert await count(AuditLog, AuditLog.action == "kill_switch_on") == 1
    assert await svc.on_decision(decision()) is None


async def test_daily_loss_limit_triggers_auto_kill(svc):
    await svc.on_decision(decision())
    await put_quote(svc.r, 1.0, 1.5)             # gap down far past the stop: unrealized ~ -14,800
    svc.cfg.risk.daily_loss_limit_pct = 1.0      # limit 10,000
    await svc.check_limits()
    ks = json.loads(await svc.r.get(KILL_KEY))
    assert ks["active"] and ks["auto"] and "daily loss limit" in ks["reason"]
    assert await count(PaperTrade, PaperTrade.status == "OPEN") == 0


async def test_manual_close_command_and_restart_recovery(svc):
    tid = await svc.on_decision(decision())
    fresh = TraderService(svc.r, SessionLocal, svc.cfg, latency=False, clock=svc.clock)
    await fresh.load_open()
    assert tid in fresh.positions and fresh.positions[tid].stop == pytest.approx(75.05)
    await svc.r.lpush(COMMANDS_KEY, json.dumps({"cmd": "close", "trade_id": tid, "user_id": "u1"}))
    await fresh.commands()
    async with SessionLocal() as s:
        assert (await s.get(PaperTrade, tid)).exit_reason == "manual"
    state = await fresh.publish_state()
    assert state["open_positions"] == [] and state["realized_today"] < 0


async def test_cooldown_after_three_losses(svc):
    for _ in range(3):
        await put_quote(svc.r, 99.5, 100.0)
        await svc.on_decision(decision())
        await put_quote(svc.r, 70.0, 70.5)
        await svc.manage()
        svc.clock.t += timedelta(minutes=1)
    await put_quote(svc.r, 99.5, 100.0)
    assert await svc.on_decision(decision()) is None
    async with SessionLocal() as s:
        assert "loss_cooldown" in (await s.execute(select(RiskEvent.rule))).scalars().all()


async def queue(r, d, at: datetime) -> None:
    await r.xadd(DECISION_STREAM, {"d": json.dumps(d)}, id=f"{int(at.timestamp() * 1000)}-0")


@pytest.mark.parametrize("protocol", [2, 3])
async def test_decision_stream_replays_unacknowledged_after_restart(fresh_db, protocol):
    r = fakeredis.aioredis.FakeRedis(protocol=protocol)
    await ensure_decision_group(r)
    await queue(r, decision(), T0)
    # the old trader received it, then died before acknowledging
    assert await r.xreadgroup(DECISION_GROUP, DECISION_CONSUMER, {DECISION_STREAM: ">"}, count=10)

    svc = await make_svc(r)
    assert await svc.read_decisions(pending=True) == 1
    assert await count(PaperTrade, PaperTrade.status == "OPEN") == 1
    assert await svc.read_decisions(pending=True) == 0          # acknowledged: not replayed again
    assert (await r.xpending(DECISION_STREAM, DECISION_GROUP))["pending"] == 0


async def test_decision_queued_before_trader_reads_is_not_lost(fresh_db):
    r = fakeredis.aioredis.FakeRedis()
    await ensure_decision_group(r)                  # the analysis worker created the group first
    await queue(r, decision(), T0)
    svc = await make_svc(r)
    assert await svc.read_decisions(pending=True) == 0
    assert await svc.read_decisions(pending=False) == 1
    assert await count(PaperTrade, PaperTrade.status == "OPEN") == 1


async def test_stale_decision_may_exit_but_never_enters(svc):
    await ensure_decision_group(svc.r)
    tid = await svc.on_decision(decision())
    old = T0 - timedelta(seconds=svc.cfg.risk.max_decision_age_s + 30)
    await queue(svc.r, decision("PUT", condition="BEARISH"), old)
    assert await svc.read_decisions(pending=False) == 1
    async with SessionLocal() as s:
        assert (await s.get(PaperTrade, tid)).exit_reason == "opposite_signal"
        assert "stale_decision" in (await s.execute(select(RiskEvent.rule))).scalars().all()
    assert await count(PaperTrade) == 1
