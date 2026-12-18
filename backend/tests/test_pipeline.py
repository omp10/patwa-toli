import asyncio
from datetime import datetime
import os

import fakeredis.aioredis
import pytest

from app.brokers.mock import MockAdapter
from app.db.init_db import init_db
from app.db.session import SessionLocal
from app.marketdata.service import MarketDataService
from app.marketdata.store import MarketStore
from app.marketdata.validator import DataValidator, entries_blocked


# ---- end-to-end with mock broker ----------------------------------------------
@pytest.fixture
async def store(fresh_db):
    r = fakeredis.aioredis.FakeRedis()
    yield MarketStore(r, SessionLocal)


async def test_service_pipeline_with_mock(store):
    svc = MarketDataService(MockAdapter(tick_interval=0.01), store, DataValidator(stale_after_s=60),
                            backfill_days=7, market_open=lambda: True)
    await svc.bootstrap()
    await svc.backfill()
    n = await svc.snapshot_chain()
    assert n == 42

    async def consume():
        async for t in svc.adapter.stream(svc.universe.streamed):
            await svc.on_tick(t)
            if svc.validator.last_seen.keys() >= {i.token for i in svc.universe.streamed}:
                return
    await asyncio.wait_for(consume(), 5)

    issues = await svc.check_health()
    assert not entries_blocked(issues)
    health = await store.get_json("md:health")
    assert health["broker"] == "mock" and health["entries_blocked"] is False
    nifty = await store.get_tick("99926000")
    assert nifty["source"] == "mock" and nifty["ltp"] > 0 and nifty["ts"]

    from sqlalchemy import func, select
    from app.db.models import Candle, OptionChainSnapshot
    async with SessionLocal() as s:
        assert (await s.execute(select(func.count()).select_from(Candle))).scalar() > 1000
        assert (await s.execute(select(func.count()).select_from(OptionChainSnapshot))).scalar() == 42


async def test_missing_feed_blocks_entries(store):
    svc = MarketDataService(MockAdapter(), store, DataValidator(stale_after_s=1), market_open=lambda: True)
    await svc.bootstrap()
    issues = await svc.check_health()  # nothing streamed yet
    assert entries_blocked(issues)
    assert (await store.get_json("md:health"))["entries_blocked"] is True


async def test_candle_service_builds_candles_from_mock_feed(store):
    from datetime import timedelta

    from app.candles.service import CandleService
    from app.indicators.engine import IndicatorParams
    from app.marketdata.clock import IST

    md = MarketDataService(MockAdapter(), store, DataValidator(stale_after_s=60), backfill_days=7,
                           market_open=lambda: True)
    await md.bootstrap()
    await md.backfill()
    cs = CandleService(store.r, SessionLocal, IndicatorParams(), warmup_days=7)
    assert await cs.load_universe()
    nifty = next(t for t in cs.by_token.values() if t.key == "nifty")
    assert nifty.engines["10m"].last is not None and nifty.engines["10m"].last.ready

    # replay one live session minute-by-minute through the tick path
    day = datetime.now(IST).date() + timedelta(days=1)
    t0 = datetime(day.year, day.month, day.day, 9, 15, tzinfo=IST)
    token = next(tok for tok, t in cs.by_token.items() if t.key == "nifty")
    closed = []
    for i in range(31):
        closed += cs.on_tick({"token": token, "ts": (t0 + timedelta(minutes=i, seconds=5)).isoformat(),
                              "ltp": 24000 + i, "volume": None})
    # a bucket still open from the warm-up history (if it ran up to "now") closes on the first new bar;
    # count only candles from the replayed session
    tfs = [tf for _, tf, snap in closed if snap.ts >= t0]
    assert tfs.count("1m") == 30 and tfs.count("10m") == 3 and tfs.count("15m") == 2
    await cs.publish(closed)
    await cs.persist()
    mtf = await store.get_json("mtf:nifty")
    assert mtf["active"] == "10m" and "15m" in mtf["views"]


async def test_chain_snapshot_has_local_greeks(store):
    md = MarketDataService(MockAdapter(), store, DataValidator(stale_after_s=60), market_open=lambda: True)
    await md.bootstrap()
    assert await md.snapshot_chain() == 42
    meta = await store.get_json("md:chain_meta")
    assert meta["forward_source"] == "parity" and meta["atm_iv"] > 0

    from sqlalchemy import select
    from app.db.models import OptionChainSnapshot
    async with SessionLocal() as s:
        rows = (await s.execute(select(OptionChainSnapshot))).scalars().all()
    with_greeks = [r for r in rows if r.delta is not None]
    assert len(with_greeks) >= 40 and all(r.greeks_source == "local" for r in with_greeks)


async def test_analysis_service_end_to_end(store):
    from app.analysis.service import AnalysisService
    from app.candles.service import CandleService
    from app.indicators.engine import IndicatorParams
    from app.strategy.config import load_strategy_config

    md = MarketDataService(MockAdapter(), store, DataValidator(stale_after_s=60), backfill_days=7,
                           market_open=lambda: True)
    await md.bootstrap()
    await md.backfill()
    assert await md.snapshot_chain() == 42
    snap = await md.adapter.snapshot(md.universe.streamed)
    for t in snap:
        await md.on_tick(t)
    cs = CandleService(store.r, SessionLocal, IndicatorParams(), warmup_days=7)
    await cs.load_universe()
    await cs.publish([(t, tf, e.last) for t in cs.by_token.values() for tf, e in t.engines.items() if e.last])

    svc = AnalysisService(store.r, SessionLocal, load_strategy_config())
    res, dec = await svc.evaluate("close_10m", persist=True)
    assert dec.condition in ("BULLISH", "BEARISH", "NEUTRAL", "NO_TRADE")
    assert (await store.get_json("decision:latest"))["trigger"] == "close_10m"
    assert res.readings["eps"].available and res.readings["india_vix"].available
    assert res.selections["CE"].atm is not None
    latest = await store.get_json("analysis:latest")
    assert latest["trigger"] == "close_10m" and len(latest["readings"]) == 9

    from sqlalchemy import func, select
    from app.db.models import AnalysisRun, ConfigVersion, Decision
    async with SessionLocal() as s:
        assert (await s.execute(select(func.count()).select_from(AnalysisRun))).scalar() == 1
        row = (await s.execute(select(Decision))).scalar_one()
        assert row.analysis_run_id and row.config_version_id and row.detail["params"]
        assert (await s.execute(select(func.count()).select_from(ConfigVersion))).scalar() == 1
    await svc.evaluate("close_10m", persist=True)  # unchanged config -> same version row
    async with SessionLocal() as s:
        assert (await s.execute(select(func.count()).select_from(ConfigVersion))).scalar() == 1

    # SOW 14.5: any stored decision can be replayed from its stored inputs and reproduces exactly
    from app.decision.replay import replay
    rp = await replay(SessionLocal, row.id)
    assert rp["mode"] == "full" and rp["what_if"] is False
    assert rp["reproduced"] is True, rp["differences"]
    wi = await replay(SessionLocal, row.id, overrides={"thresholds": {"min_score_difference": 99}})
    assert wi["what_if"] is True and wi["reproduced"] is None
    assert wi["replayed"]["entry_permitted"] is False
    async with SessionLocal() as s:                       # a decision from before inputs were stored
        (await s.get(AnalysisRun, row.analysis_run_id)).inputs = None
        await s.commit()
    old = await replay(SessionLocal, row.id)
    assert old["mode"] == "decision_only" and old["reproduced"] is True, old["differences"]
    import pytest as _pt
    with _pt.raises(LookupError):
        await replay(SessionLocal, "missing")


def test_analysis_runs_once_per_candle_close():
    """The index and the future each announce the same 10m close; only one decision may follow."""
    from app.analysis.service import AnalysisService
    from app.strategy.config import load_strategy_config

    svc = AnalysisService(None, None, load_strategy_config())
    tf = svc.cfg.timeframes.active
    end = "2026-12-17T04:55:00+00:00"
    assert svc.close_to_evaluate({"timeframes": [tf], "closed_at": {tf: end}}) == end    # index close
    assert svc.close_to_evaluate({"timeframes": [tf], "closed_at": {}}) is None          # future close
    assert svc.close_to_evaluate({"timeframes": [tf], "closed_at": {tf: end}}) is None   # same candle again
    assert svc.close_to_evaluate({"timeframes": [tf]}) is None                           # start-up re-publish
    assert svc.close_to_evaluate({"timeframes": ["1m"], "closed_at": {"1m": end}}) is None
    nxt = "2026-12-17T05:05:00+00:00"
    assert svc.close_to_evaluate({"timeframes": [tf], "closed_at": {tf: nxt}}) == nxt
