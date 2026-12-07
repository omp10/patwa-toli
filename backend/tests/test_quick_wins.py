"""Client quick wins: 30m/1h/4h timeframes, ATR stop (x1-5), 2:1 default R:R, NIFTY-points targets,
connection and delay monitoring."""
from datetime import datetime, timedelta, timezone

import fakeredis.aioredis
import pytest
from pydantic import ValidationError

from app.backtest.engine import needed_warmup
from app.brokers.base import Bar
from app.candles.builder import TIMEFRAMES, CandleSet, bars_per_session, warmup_days, warmup_sessions
from app.indicators.engine import IndicatorEngine, IndicatorParams
from app.indicators.streaming import ATR
from app.marketdata.clock import IST
from app.monitoring.latency import ConnectionStats, Rolling, read_stage, record, summarize
from app.strategy.config import StrategyConfig, load_strategy_config
from app.trading import position as pm
from app.trading.exits import plan_exits
from app.trading.sizing import size_position

CFG = load_strategy_config()
R, EX = CFG.risk, CFG.execution
T0 = datetime(2026, 12, 3, 10, 30, tzinfo=IST)


def risk(**kw):
    return R.model_copy(update=kw)


# ---- timeframes ------------------------------------------------------------------
def test_long_timeframes_are_session_aligned():
    assert {"30m", "1h", "4h"} <= set(TIMEFRAMES)
    assert (bars_per_session("30m"), bars_per_session("1h"), bars_per_session("4h")) == (13, 7, 2)
    cs = CandleSet(["1m", "1h", "4h"])
    day = datetime(2026, 12, 3, 9, 15, tzinfo=IST)
    out = []
    for i in range(375):  # one full session of 1m bars, 09:15 .. 15:29
        ts = (day + timedelta(minutes=i)).astimezone(timezone.utc)
        out += cs.on_minute_bar(Bar(ts, 100 + i, 101 + i, 99 + i, 100.5 + i, 10))
    out += cs.flush(day.replace(hour=15, minute=31).astimezone(timezone.utc))
    starts = lambda tf: [b.ts.astimezone(IST).strftime("%H:%M") for t, b in out if t == tf]  # noqa: E731
    assert starts("1h") == ["09:15", "10:15", "11:15", "12:15", "13:15", "14:15", "15:15"]
    assert starts("4h") == ["09:15", "13:15"]
    first_4h = next(b for t, b in out if t == "4h")
    assert first_4h.open == 100 and first_4h.close == 100.5 + 239 and first_4h.volume == 2400


def test_warmup_covers_the_longest_timeframe():
    need = IndicatorParams().bars_needed()       # EMA 50
    assert need == 50
    assert warmup_sessions("4h", need) == 25 and warmup_sessions("1h", need) == 8
    assert warmup_days("4h", need) == 38 and warmup_days("1m", need) == 4
    # backtests replay enough sessions for the tested timeframes, never less than configured
    assert needed_warmup(CFG, ["3m", "5m", "10m"]) == CFG.backtest.warmup_days
    assert needed_warmup(CFG, ["1h"]) == 8 and needed_warmup(CFG, ["4h"]) == 25


def test_timeframe_config_is_validated():
    base = CFG.model_dump()
    ok = {**base, "timeframes": {**base["timeframes"], "active": "1h", "higher": "4h", "compare": ["15m", "30m"]}}
    assert StrategyConfig.model_validate(ok).timeframes.active == "1h"
    for bad in ({"active": "2h"}, {"active": "1h", "higher": "15m"}, {"compare": ["7m"]}):
        with pytest.raises(ValidationError):
            StrategyConfig.model_validate({**base, "timeframes": {**base["timeframes"], **bad}})
    with pytest.raises(ValidationError):
        StrategyConfig.model_validate({**base, "backtest": {**base["backtest"], "timeframes": ["2h"]}})


# ---- ATR -------------------------------------------------------------------------
def test_wilder_atr():
    a = ATR(3)
    assert a.update(10, 8, 9) is None              # TR 2
    assert a.update(12, 9, 11) is None             # TR max(3, |12-9|, |9-9|) = 3
    assert a.update(11, 10, 10.5) == pytest.approx((2 + 3 + 1) / 3)
    assert a.update(15, 11, 14) == pytest.approx((2 * 2 + 4.5) / 3)   # gap: |15 - 10.5| = 4.5


def test_snapshot_carries_atr():
    e = IndicatorEngine(IndicatorParams(atr_period=2), 5)
    t = datetime(2026, 12, 3, 4, 0, tzinfo=timezone.utc)
    assert e.update(Bar(t, 100, 102, 99, 101, 1)).atr is None
    assert e.update(Bar(t + timedelta(minutes=5), 101, 104, 100, 103, 1)).atr == pytest.approx(3.5)


# ---- stops and targets -----------------------------------------------------------
def test_default_is_premium_stop_with_2_to_1_targets():
    assert R.stop_mode == "premium_pct" and R.target_rr == [1.0, 2.0] and R.max_rr == 2.0
    p = pm.open_position("t", "S", "1", "CALL", 75, 0.05, 100.0, 150, T0, R)
    assert (p.stop, p.target1, p.target2) == (75.0, 125.0, 150.0)     # risk 25 -> T1 1R, T2 2R


def test_atr_stop_uses_delta_times_atr_times_multiplier():
    r = risk(stop_mode="atr", atr_multiplier=2)
    plan = plan_exits(150, r, delta=0.5, atr=20)      # index may move 40 pts -> premium 20
    assert plan.stop_mode == "atr" and plan.stop_distance == 20
    assert plan.target_distances == (20, 40)
    p = pm.open_position("t", "S", "1", "PUT", 75, 0.05, 150.0, 75, T0, r, plan)
    assert (p.stop, p.target1, p.target2) == (130.0, 170.0, 190.0)
    assert plan_exits(150, r, delta=-0.5, atr=20).stop_distance == 20   # puts: |delta|


def test_atr_multiplier_range_and_clamps():
    with pytest.raises(ValidationError):
        risk(stop_mode="atr").model_validate({**R.model_dump(), "atr_multiplier": 6})
    with pytest.raises(ValidationError):
        risk(stop_mode="atr").model_validate({**R.model_dump(), "atr_multiplier": 0.5})
    r = risk(stop_mode="atr", atr_multiplier=5)
    assert plan_exits(100, r, 0.5, 100).stop_distance == 60       # capped at 60% of premium
    assert plan_exits(100, risk(stop_mode="atr", atr_multiplier=1), 0.5, 2).stop_distance == 5   # 5% floor


def test_atr_stop_falls_back_without_atr_or_delta():
    r = risk(stop_mode="atr")
    for delta, atr in ((0.5, None), (None, 20)):
        plan = plan_exits(100, r, delta, atr)
        assert plan.stop_mode == "premium_pct" and plan.stop_distance == 25 and "unavailable" in plan.basis


def test_points_target_and_rr_cap():
    r = risk(target_mode="points", target_points=[50, 100], max_rr=None)
    assert plan_exits(100, r, 0.5).target_distances == (25, 50)        # 100 NIFTY pts x delta 0.5
    capped = plan_exits(100, risk(target_mode="points", target_points=[50, 100], max_rr=1.5), 0.5)
    assert capped.target_distances == (25, 37.5) and "capped" in capped.basis
    assert plan_exits(100, r, None).target_mode == "rr"                # no delta: R multiples
    with pytest.raises(ValidationError):
        R.model_validate({**R.model_dump(), "target_points": [100, 50]})


def test_sizing_uses_the_plan_stop():
    wide = size_position(100, 75, 1e9, R, EX, stop_distance=50)
    tight = size_position(100, 75, 1e9, R, EX, stop_distance=10)
    assert wide.risk_per_lot > tight.risk_per_lot and wide.lots < tight.lots
    assert size_position(100, 75, 1e9, R, EX).risk_per_lot == size_position(100, 75, 1e9, R, EX, 25).risk_per_lot


# ---- monitoring ------------------------------------------------------------------
def test_latency_summary_and_connection_stats():
    assert summarize([]) is None
    s = summarize([float(x) for x in range(1, 101)])
    assert (s["p50"], s["p95"], s["max"], s["last"], s["n"]) == (51, 96, 100, 100, 100)
    roll = Rolling(3)
    for x in (1, 2, 3, 4):
        roll.add(x)
    assert roll.summary()["n"] == 3 and roll.summary()["last"] == 4
    c = ConnectionStats()
    c.up()
    c.down("ConnectionClosed: 1006")
    c.up()
    assert c.to_dict()["reconnects"] == 1 and c.disconnects == 1 and c.connected and "1006" in c.last_error


async def test_stage_samples_round_trip_through_redis():
    r = fakeredis.aioredis.FakeRedis(decode_responses=True)
    for ms in (120.0, 80.0, 300.0):
        await record(r, "decision", ms)
    out = await read_stage(r, "decision")
    assert out["n"] == 3 and out["last"] == 300.0 and out["max"] == 300.0 and out["last_at"]
    assert await read_stage(r, "order") is None
