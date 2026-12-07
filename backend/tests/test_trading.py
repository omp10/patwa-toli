"""Pure Phase 6 logic: costs, fills, sizing, risk checks, position management."""
from datetime import datetime, timedelta, timezone

import pytest

from app.marketdata.clock import IST
from app.strategy.config import load_strategy_config
from app.trading import position as pm
from app.trading.costs import order_costs
from app.trading.fills import Level, simulate
from app.trading.risk import OpenPos, RiskState, available_capital, check_entry, daily_limit_breached
from app.trading.sizing import size_position

CFG = load_strategy_config()
EX = CFG.execution
# position-management tests below were written for 1.5R / 3R targets; the shipped default (1R / 2R, capped at 2R)
# is covered in test_exits.py
R = CFG.risk.model_copy(update={"target_rr": [1.5, 3.0], "max_rr": None})
LOT = 75
T0 = datetime(2026, 12, 3, 10, 30, tzinfo=IST)   # inside the entry window


# ---- costs -----------------------------------------------------------------
def test_costs_buy_has_stamp_no_stt_sell_has_stt_no_stamp():
    b, s = order_costs("BUY", 100, LOT, EX), order_costs("SELL", 100, LOT, EX)
    assert b.stamp > 0 and b.stt == 0
    assert s.stt == pytest.approx(7500 * 0.001) and s.stamp == 0
    assert b.brokerage == 20 and b.gst == pytest.approx((20 + b.exchange + b.sebi) * 0.18, abs=0.02)
    assert s.total > b.total - b.stamp


# ---- fills -----------------------------------------------------------------
def test_buy_walks_the_ask_side_and_adds_slippage():
    book = [Level(100, 75), Level(101, 75), Level(102, 1000)]
    f = simulate("BUY", 150, book, 0.05, LOT, EX)
    assert f.status == "FILLED" and f.filled_qty == 150
    assert f.avg_price == pytest.approx(100.5 + 0.05)          # never the LTP, never the best price alone
    assert f.slippage == pytest.approx(0.55)


def test_sell_slippage_lowers_price():
    f = simulate("SELL", 75, [Level(50, 500)], 0.05, LOT, EX)
    assert f.avg_price == pytest.approx(49.95)


def test_partial_fill_whole_lots_only():
    f = simulate("BUY", 300, [Level(100, 160)], 0.05, LOT, EX)
    assert f.status == "PARTIAL" and f.filled_qty == 150


def test_partial_fill_disabled_rejects():
    ex = EX.model_copy(update={"allow_partial_fills": False})
    assert simulate("BUY", 300, [Level(100, 160)], 0.05, LOT, ex).status == "REJECTED"


@pytest.mark.parametrize("qty,book,reason", [
    (100, [Level(100, 1000)], "multiple of lot"),
    (1875, [Level(100, 9999)], "freeze"),
    (75, [], "no quotes"),
    (75, [Level(100, 50)], "too thin"),
])
def test_rejections(qty, book, reason):
    f = simulate("BUY", qty, book, 0.05, LOT, EX)
    assert f.status == "REJECTED" and reason in f.reason


def test_sell_falls_back_to_ltp_when_book_empty():
    f = simulate("SELL", 75, [], 0.05, LOT, EX, fallback_price=40)
    assert f.status == "FILLED" and f.avg_price == pytest.approx(39.95)


# ---- sizing ----------------------------------------------------------------
def test_size_limited_by_risk_budget():
    s = size_position(100, LOT, 400_000, R, EX)
    # budget 5000; risk/lot = 25*75 + costs ~ 1875+~50 -> 2 lots
    assert s.lots == 2 and s.qty == 150 and s.limited_by == "risk budget"


def test_size_limited_by_capital_and_max_lots():
    assert size_position(100, LOT, 10_000, R, EX).limited_by == "available capital"
    assert size_position(100, LOT, 10_000, R, EX).lots == 1
    cheap = size_position(2, LOT, 400_000, R, EX)
    assert cheap.lots == R.max_lots and cheap.limited_by == "max lots"


def test_size_zero_when_one_lot_is_too_risky():
    assert size_position(400, LOT, 400_000, R, EX).lots == 0


# ---- risk ------------------------------------------------------------------
def pos(symbol="NIFTY24000CE", direction="CALL", outlay=15_000, unrl=0.0):
    return OpenPos("t", symbol, direction, outlay, unrl)


def test_clean_state_allows_entry():
    v = check_entry("CALL", "NIFTY24000CE", RiskState(T0), R)
    assert v.allowed and v.available_capital == pytest.approx(400_000)


@pytest.mark.parametrize("state,rule", [
    (RiskState(T0, kill_switch=True, kill_reason="manual"), "kill_switch"),
    (RiskState(T0, data_blocked=True), "market_data"),
    (RiskState(T0, realized_today=-15_000), "daily_loss_limit"),
    (RiskState(T0.replace(hour=9, minute=16)), "entry_window"),
    (RiskState(T0.replace(hour=15, minute=5)), "entry_window"),
    (RiskState(T0, open_positions=[pos("A", "PUT"), pos("B", "PUT")]), "max_positions"),
    (RiskState(T0, open_positions=[pos()]), "duplicate_contract"),
    (RiskState(T0, open_positions=[pos("NIFTY23900CE")]), "duplicate_direction"),
    (RiskState(T0, open_positions=[pos(unrl=-500)]), "averaging_down"),
    (RiskState(T0, consecutive_losses=3, last_loss_at=T0 - timedelta(minutes=10)), "loss_cooldown"),
    (RiskState(T0, open_positions=[pos("X", "PUT", 400_000)]), "capital"),
])
def test_entry_blocked(state, rule):
    v = check_entry("CALL", "NIFTY24000CE", state, R)
    assert not v.allowed and rule in [x[0] for x in v.failures]


def test_cooldown_expires():
    s = RiskState(T0, consecutive_losses=3, last_loss_at=T0 - timedelta(minutes=61))
    assert check_entry("CALL", "NIFTY24000CE", s, R).allowed


def test_unrealized_counts_toward_daily_limit():
    s = RiskState(T0, realized_today=-10_000, open_positions=[pos("A", "PUT", 10_000, -5_000)])
    assert daily_limit_breached(s, R)


def test_available_capital_caps_at_max_use_and_cash():
    assert available_capital(RiskState(T0, open_positions=[pos(outlay=100_000)]), R) == pytest.approx(300_000)


# ---- position management -----------------------------------------------------
def opened(price=100.0, qty=150, ts=T0):
    return pm.open_position("t1", "NIFTY24000CE", "123", "CALL", LOT, 0.05, price, qty, ts, R)


def test_open_sets_stop_and_targets():
    p = opened()
    assert (p.stop, p.target1, p.target2) == (75.0, 137.5, 175.0)


def test_stop_loss_exit():
    p = opened()
    a = pm.on_quote(p, 74, T0 + timedelta(minutes=1), R)
    assert a == [pm.Action("EXIT", "stop_loss", 150, detail="bid 74 <= stop 75.0")]


def test_t1_partial_then_breakeven_then_trailing_stop():
    p = opened()
    acts = pm.on_quote(p, 138, T0 + timedelta(minutes=5), R)
    kinds = [(a.kind, a.reason) for a in acts]
    assert ("EXIT", "target1_partial") in kinds and ("MOVE_SL", "breakeven") in kinds
    assert next(a for a in acts if a.reason == "target1_partial").qty == 75
    assert ("NOTE", "trailing_activated") in kinds
    assert p.stop == pytest.approx(113.0)      # 138 - 1R(25)
    p.qty_open = 75
    out = pm.on_quote(p, 112, T0 + timedelta(minutes=6), R)
    assert out[0].kind == "EXIT" and out[0].reason == "trailing_stop" and out[0].qty == 75


def test_t1_with_single_lot_holds_for_t2():
    p = opened(qty=75)
    acts = pm.on_quote(p, 138, T0 + timedelta(minutes=5), R)
    assert not [a for a in acts if a.kind == "EXIT"]
    assert ("NOTE", "target1_reached") in [(a.kind, a.reason) for a in acts]


def test_target2_exit():
    p = opened()
    assert pm.on_quote(p, 176, T0 + timedelta(minutes=5), R)[0].reason == "target2"


def test_breakeven_stop_reason():
    p = opened(qty=75)
    pm.on_quote(p, 120, T0 + timedelta(minutes=5), R)   # trailing below entry? stop = 120-25=95
    p.t1_done, p.trailing_active, p.stop = True, False, 100.0
    assert pm.on_quote(p, 99, T0 + timedelta(minutes=6), R)[0].reason == "breakeven_stop"


def test_time_and_session_exits():
    p = opened()
    assert pm.on_quote(p, 101, T0 + timedelta(minutes=90), R)[-1].reason == "time_exit"
    late = opened(ts=T0.replace(hour=15, minute=0))
    assert pm.on_quote(late, 101, T0.replace(hour=15, minute=15), R)[-1].reason == "session_end"


def dec(condition="NEUTRAL", flags=(), eps=None, trigger="close_10m"):
    params = [{"parameter": "eps", "available": True, "bullish_points": eps[0], "bearish_points": eps[1]}] if eps else []
    return {"trigger": trigger, "condition": condition, "classification": "A_PLUS", "flags": list(flags),
            "params": params}


def test_decision_exits():
    p = opened()
    assert pm.on_decision(p, dec("BEARISH"), R).reason == "opposite_signal"
    assert pm.on_decision(p, dec(flags=["NO_TRADE:vix_abnormal spike"]), R).reason == "market_condition"
    assert pm.on_decision(p, dec(eps=(2.0, 6.0)), R).reason == "technical_reversal"
    assert pm.on_decision(p, dec(eps=(6.0, 2.0)), R) is None
    assert pm.on_decision(p, dec("BEARISH", trigger="refresh"), R) is None   # provisional never exits


# ---- performance metrics -----------------------------------------------------
def test_performance_metrics():
    from app.performance.metrics import compute, expiry_type
    t = lambda m, pnl, d="CALL", r="target2": {"id": str(m), "entry_ts": T0 + timedelta(minutes=m),
                                                "exit_ts": T0 + timedelta(minutes=m + 20), "realized_pnl": pnl,
                                                "gross_pnl": pnl + 50, "charges": 50, "direction": d,
                                                "exit_reason": r, "expiry": "2026-12-29"}
    out = compute([t(0, 1000), t(30, -400, "PUT", "stop_loss"), t(60, -600, "PUT", "stop_loss"), t(90, 2000)],
                  1_000_000, signals=7)
    s = out["summary"]
    assert (s["trades"], s["wins"], s["losses"], s["win_rate"]) == (4, 2, 2, 50.0)
    assert s["net_pnl"] == 2000 and s["total_costs"] == 200 and s["expectancy"] == 500
    assert s["profit_factor"] == 3.0 and s["avg_profit"] == 1500 and s["avg_loss"] == -500
    assert s["max_drawdown"] == 1000 and s["max_consecutive_losses"] == 2 and s["avg_holding_minutes"] == 20
    assert out["equity_curve"][-1]["equity"] == 1_002_000 and out["by_direction"]["PUT"]["net"] == -1000
    assert out["by_expiry_type"] == {"monthly": {"trades": 4, "wins": 2, "net": 2000, "win_rate": 50.0}}
    assert expiry_type("2026-12-08") == "weekly" and expiry_type("2026-12-29") == "monthly"
    assert compute([], 1_000_000)["summary"]["win_rate"] is None
