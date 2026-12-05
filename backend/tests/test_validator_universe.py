from datetime import date, datetime, timedelta, timezone


from app.brokers.base import Bar, Instrument, Tick
from app.brokers.mock import MockAdapter
from app.marketdata.universe import build_universe, needs_rebuild, strike_step
from app.marketdata.validator import DataValidator, check_candles, entries_blocked

NOW = datetime(2026, 12, 4, 5, 0, tzinfo=timezone.utc)
IDX = Instrument("99926000", "Nifty 50", "NIFTY", "NSE", "INDEX", None, None, 1, 0.05)
OPT = Instrument("1", "X", "NIFTY", "NFO", "CE", date(2026, 12, 8), 24000.0, 75, 0.05)


def tick(token="99926000", ltp=24000.0, ts=NOW, **kw):
    return Tick(token=token, ts=ts, ltp=ltp, source="t", **kw)


# ---- validator ---------------------------------------------------------------
def test_rejects_invalid_and_future_and_out_of_order():
    v = DataValidator()
    ok, iss = v.check_tick(tick(ltp=0), IDX, NOW)
    assert not ok and iss[0].severity == "critical"
    ok, _ = v.check_tick(tick(ts=NOW + timedelta(minutes=1)), IDX, NOW)
    assert not ok
    assert v.check_tick(tick(), IDX, NOW)[0]
    ok, iss = v.check_tick(tick(ts=NOW - timedelta(seconds=1), ltp=24001), IDX, NOW)
    assert not ok and iss[0].kind == "out_of_order"


def test_duplicate_and_jump_and_crossed():
    v = DataValidator()
    v.check_tick(tick(seq=1), IDX, NOW)
    assert v.check_tick(tick(seq=1, ltp=24001), IDX, NOW)[1][0].kind == "duplicate"
    ok, iss = v.check_tick(tick(seq=2, ltp=25000, ts=NOW + timedelta(seconds=1)), IDX, NOW + timedelta(seconds=1))
    assert ok and iss[0].kind == "jump"
    ok, iss = v.check_tick(tick("1", 100, bid=101, ask=99), OPT, NOW)
    assert ok and iss[0].kind == "crossed"


def test_staleness_blocks_entries_only_for_critical_feeds():
    v = DataValidator(stale_after_s=10)
    v.check_tick(tick(), IDX, NOW)
    v.check_tick(tick("1", 100), OPT, NOW)
    assert v.check_staleness({"99926000": True, "1": False}, NOW + timedelta(seconds=5)) == []
    later = v.check_staleness({"99926000": True, "1": False}, NOW + timedelta(seconds=30))
    assert entries_blocked(later)
    only_opt = DataValidator(stale_after_s=10)
    only_opt.check_tick(tick(), IDX, NOW + timedelta(seconds=30))
    only_opt.check_tick(tick("1", 100), OPT, NOW)
    assert not entries_blocked(only_opt.check_staleness({"99926000": True, "1": False}, NOW + timedelta(seconds=30)))
    v.set_disconnected("ws down")
    assert entries_blocked(v.check_staleness({}, NOW))


def test_candle_checks():
    m = timedelta(minutes=1)
    bars = [Bar(NOW, 10, 11, 9, 10.5, 1), Bar(NOW + m, 10, 11, 9, 10, 1), Bar(NOW + 4 * m, 10, 9, 11, 10, 1)]
    kinds = sorted(i.kind for i in check_candles(bars, m, "x"))
    assert kinds == ["candle_gap", "candle_invalid"]


# ---- universe ----------------------------------------------------------------
async def test_universe_from_mock():
    m = MockAdapter(today=date(2026, 12, 4), spot=24013)
    insts = await m.instruments()
    u = build_universe(insts, 24013, date(2026, 12, 4), 10)
    assert u.strike_step == 50 and u.atm == 24000
    assert u.expiry == date(2026, 12, 8)  # nearest Tuesday
    assert len(u.options) == 42  # 21 strikes x CE/PE
    assert min(o.strike for o in u.options) == 23500 and max(o.strike for o in u.options) == 24500
    assert u.future and u.vix and len(u.stocks) == 5
    assert not needs_rebuild(u, 24200) and needs_rebuild(u, 24400)


def test_strike_step_uses_most_common_gap():
    assert strike_step([100, 150, 200, 250, 300, 325]) == 50


