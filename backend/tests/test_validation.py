"""Real-data validation tools: broker check, option-history rebuild, signal follow-through."""
from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace

import fakeredis.aioredis
from sqlalchemy import select

from app.analysis.selection import evaluate
from app.brokers.base import Bar, Instrument
from app.brokers.mock import MockAdapter
from app.db.models import OptionChainSnapshot
from app.db.session import SessionLocal
from app.marketdata.clock import IST
from app.reports import catalog
from app.validation import broker_check as bc
from app.validation import option_history as oh

OPEN = datetime(2026, 12, 3, 5, 0, tzinfo=timezone.utc)      # Thursday 10:30 IST
CLOSED = datetime(2026, 12, 5, 5, 0, tzinfo=timezone.utc)    # Saturday


async def test_broker_check_against_mock_market_open():
    a = MockAdapter(tick_interval=0.05, today=OPEN.astimezone(IST).date())
    res = await bc.run_checks(a, stream_seconds=1.5, now=OPEN)
    by = {c["name"]: c for c in res["checks"]}
    assert by["login"]["status"] == "pass" and by["instrument master"]["status"] in ("pass", "warn")
    assert by["history: NIFTY 1m"]["status"] == "pass", by["history: NIFTY 1m"]
    assert by["quotes: coverage"]["status"] == "pass"
    assert by["stream: ticks"]["status"] == "pass" and "stream: latency" in by
    assert res["verdict"] in ("pass", "warn")


async def test_broker_check_market_closed_skips_stream_and_reports_login_failure():
    a = MockAdapter(today=CLOSED.astimezone(IST).date())
    res = await bc.run_checks(a, stream_seconds=5, now=CLOSED)
    assert {c["name"]: c["status"] for c in res["checks"]}["stream"] == "skip"

    class Broken(MockAdapter):
        async def connect(self):
            raise PermissionError("Invalid totp")
    res = await bc.run_checks(Broken(), now=CLOSED)
    assert res["verdict"] == "fail" and res["checks"] == [{"name": "login", "status": "fail",
                                                           "detail": "PermissionError: Invalid totp",
                                                           "ms": res["checks"][0]["ms"]}]


def test_history_and_greeks_grading():
    day = date(2026, 12, 2)
    full = [Bar(t, 1, 1, 1, 1, 1) for t in bc.session_minutes(day)]
    assert bc.grade_history(full, [day])[0] == "pass"
    assert bc.grade_history(full[::2], [day])[0] == "warn"
    shifted = full + [Bar(full[0].ts.replace(hour=16), 1, 1, 1, 1, 1)]
    assert bc.grade_history(shifted, [day])[0] == "fail"
    assert bc.grade_history([], [day])[0] == "fail"
    G = SimpleNamespace
    ok = [G(side="CE", strike=24000, delta=0.52, gamma=0.001, vega=10), G(side="PE", strike=24000, delta=-0.48, gamma=0.001, vega=10)]
    assert bc.grade_greeks(ok, 24010, 50)[0] == "pass"
    assert bc.grade_greeks([G(side="CE", strike=24000, delta=-0.5, gamma=0.001, vega=1)] * 3, 24000, 50)[0] == "fail"
    assert bc.grade_greeks([], 24000, 50)[0] == "warn"


def test_plan_skips_days_whose_weekly_expiry_is_gone():
    inst = lambda exp, k, side: Instrument(f"{exp}{k}{side}", "x", "NIFTY", "NFO", side, exp, k, 75, 0.05)  # noqa: E731
    exp = date(2026, 12, 8)
    opts = [inst(exp, 24000 + 50 * k, s) for k in range(-10, 11) for s in ("CE", "PE")]
    days = [date(2026, 11, 30), date(2026, 12, 1), date(2026, 12, 2)]
    p = oh.plan(opts, {d: (23990, 24060) for d in days[1:]} | {days[0]: (24000, 24000)}, days, strikes=2)
    assert p.covered == {date(2026, 12, 1): exp, date(2026, 12, 2): exp}
    assert "no longer listed" in p.skipped[date(2026, 11, 30)]
    assert sorted({i.strike for i, _ in p.needed.values()}) == [23900, 23950, 24000, 24050, 24100, 24150]


def test_chain_rows_close_stamped_ffill_and_cumulative_volume():
    exp = date(2026, 12, 8)
    inst = Instrument("1", "NIFTY08DEC2624000CE", "NIFTY", "NFO", "CE", exp, 24000.0, 75, 0.05)
    t0 = datetime(2026, 12, 2, 3, 45, tzinfo=timezone.utc)    # 09:15 IST
    spot = {t0 + timedelta(minutes=i): 24000.0 for i in range(10)}
    bars = [Bar(t0, 150, 151, 149, 150, 100), Bar(t0 + timedelta(minutes=1), 150, 152, 150, 151, 50)]
    rows = oh.chain_rows(inst, bars, spot, spread_pct=0.5, rate=0.065, source="angelone_history")
    assert [r["ts"] for r in rows][:2] == [t0 + timedelta(seconds=59), t0 + timedelta(minutes=1, seconds=59)]
    assert len(rows) == 7                                     # minute 1 + 5 forward-filled minutes, then stale
    assert rows[1]["volume"] == 150 and rows[-1]["ltp"] == 151 and rows[0]["oi"] is None
    assert rows[0]["bid"] < 150 < rows[0]["ask"] and rows[0]["iv"] and 0.4 < rows[0]["delta"] < 0.7


async def test_backfill_from_mock_writes_history_rows(fresh_db):
    a = MockAdapter(today=date(2026, 12, 3))
    res = await oh.backfill(a, SessionLocal, days=4, strikes=1, today=date(2026, 12, 3), log=lambda *_: None)
    assert set(res["sessions"]) == {"2026-12-01", "2026-12-02"} and res["rows"] > 0
    assert "2026-11-27" in res["skipped"]
    async with SessionLocal() as s:
        rows = (await s.execute(select(OptionChainSnapshot))).scalars().all()
    assert rows and {r.source for r in rows} == {"mock_history"} and all(r.ts.second == 59 for r in rows)
    again = await oh.backfill(a, SessionLocal, days=4, strikes=1, today=date(2026, 12, 3), log=lambda *_: None)
    async with SessionLocal() as s:
        assert len((await s.execute(select(OptionChainSnapshot))).scalars().all()) == again["rows"]   # idempotent


def test_liquidity_judged_on_volume_when_oi_unknown():
    from app.analysis.inputs import ContractQuote
    from app.strategy.config import load_strategy_config
    cfg = load_strategy_config()
    base = dict(symbol="X", token="1", side="CE", expiry=date(2026, 12, 8), strike=24000.0, lot_size=75, ltp=120.0,
                bid=119.9, ask=120.1, bid_qty=None, ask_qty=None, volume=cfg.contract.min_volume * 2, oi=None,
                iv=14.0, delta=0.5, gamma=0.001, theta=-10.0, vega=10.0)
    fields = ContractQuote.__dataclass_fields__
    q = ContractQuote(**{k: v for k, v in base.items() if k in fields})
    x = SimpleNamespace(spot=24000.0, now=OPEN, realized_vol=None, atm_iv=None, atm_iv_then=None)
    c = evaluate(q, "ATM", x, cfg.contract, cfg.risk)
    assert c.checks["liquidity"].passed and "OI unavailable" in c.checks["liquidity"].detail
    q0 = ContractQuote(**{**{k: v for k, v in base.items() if k in fields}, "oi": 0})
    assert not evaluate(q0, "ATM", x, cfg.contract, cfg.risk).checks["liquidity"].passed


def test_follow_through_uses_only_closed_bars():
    t = datetime(2026, 12, 3, 5, 0, tzinfo=timezone.utc)
    closes = {t - timedelta(minutes=1): 100.0, t + timedelta(minutes=4): 110.0, t + timedelta(minutes=14): 90.0,
              t: 5000.0}                                      # the bar opening at decision time is not used
    d = SimpleNamespace(ts=t + timedelta(seconds=2), condition="BEARISH")
    r = catalog.follow_through([d], closes)[0]
    assert r["moves"] == {5: -10.0, 15: 10.0}
    assert catalog._ft_stats([r]) == [0.0, -10.0, 100.0, 10.0, None, None]


async def test_health_report_shows_last_broker_check(fresh_db):
    r = fakeredis.aioredis.FakeRedis()
    rep = await catalog.build("health", SessionLocal, r, {})
    assert any("broker_check" in n for n in rep.notes)
    res = await bc.run_checks(MockAdapter(), stream_seconds=0, now=CLOSED)
    import json
    await r.set(bc.RESULT_KEY, json.dumps(res))
    rep = await catalog.build("health", SessionLocal, r, {})
    assert any(t.title == "Last broker check" for t in rep.tables)
