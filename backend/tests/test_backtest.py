"""Phase 8: history hygiene, no look-ahead, simulated book, conditions, full job on SQLite."""
import json
import random
from datetime import date, datetime, timedelta, timezone

import fakeredis.aioredis
import pytest

from app.backtest.broker import SimBook
from app.backtest.conditions import classify
from app.backtest.engine import Replay, Symbols, trade_rows
from app.backtest.history import MIN, Chains, ChainRow, History, Series, clean_minutes, session_minutes
from app.backtest.report import build
from app.backtest.synthetic import chain_rows
from app.brokers.base import Bar
from app.marketdata.clock import IST
from app.strategy.config import load_strategy_config

DAYS = [date(2026, 11, 30), date(2026, 12, 1), date(2026, 12, 2), date(2026, 12, 3)]   # Mon-Thu


def loose_cfg(**risk):
    """Thresholds opened up so the replay actually trades (the machinery is under test, not the strategy)."""
    cfg = load_strategy_config().model_copy(deep=True)
    t = cfg.thresholds
    t.a_plus, t.qualified, t.watch, t.min_score_difference, t.min_contract_score = 3, 2, 1, 0, 0
    cfg.decision.required = []
    cfg.backtest.warmup_days = 1
    for k, v in risk.items():
        setattr(cfg.risk, k, v)
    return cfg


def make_history(days=DAYS, seed=3, chain_every=1) -> History:
    rng = random.Random(seed)
    series = {s: Series() for s in ("Nifty 50", "India VIX", "NIFTY29DEC26FUT", "AAA-EQ", "BBB-EQ")}
    px = {"Nifty 50": 24000.0, "India VIX": 13.0, "NIFTY29DEC26FUT": 24080.0, "AAA-EQ": 1000.0, "BBB-EQ": 2000.0}
    chains, oi = {}, {}
    for d in days:
        drift = 0.0004 if d.day % 2 else -0.0004
        for m in session_minutes(d):
            for s in series:
                o = px[s]
                c = o * (1 + (drift if s != "India VIX" else 0) + rng.gauss(0, 0.0006))
                px[s] = c
                series[s].ts.append(m)
                series[s].bars.append(Bar(m, o, max(o, c) * 1.0002, min(o, c) * 0.9998, c,
                                          0 if s in ("Nifty 50", "India VIX") else rng.randint(1000, 9000),
                                          100000 if "FUT" in s else None))
            if (m.minute % chain_every) == 0:
                ts = m + MIN - timedelta(seconds=1)
                for r in chain_rows(ts, px["Nifty 50"], px["India VIX"], 6, 50, rng, oi):
                    chains.setdefault(r["expiry"], {})[ts] = chains.get(r["expiry"], {}).get(ts, {})
                    chains[r["expiry"]][ts][(r["strike"], r["side"])] = ChainRow(
                        r["strike"], r["side"], r["ltp"], r["bid"], r["ask"], r["bid_qty"], r["ask_qty"], r["volume"],
                        r["oi"], r["iv"], r["delta"], r["gamma"], r["theta"], r["vega"])
    ch = Chains(sources={"synthetic"})
    for e, by_ts in chains.items():
        tss = sorted(by_ts)
        ch.by_expiry[e] = (tss, [by_ts[t] for t in tss])
    return History(series, ch, list(days))


SYM = Symbols("Nifty 50", "India VIX", ["NIFTY29DEC26FUT"], {"AAA": ("AAA-EQ", 60.0), "BBB": ("BBB-EQ", 40.0)})


# ---- data hygiene ----------------------------------------------------------------
def test_clean_minutes_keeps_aligned_session_bars_once():
    t = datetime(2026, 12, 1, 4, 0, tzinfo=timezone.utc)          # 09:30 IST
    rows = [("N", t, 1, 1, 1, 1, 0, None, "built"), ("N", t, 2, 2, 2, 2, 0, None, "angelone"),
            ("N", t + timedelta(seconds=17), 3, 3, 3, 3, 0, None, "mock"),             # unaligned
            ("N", datetime(2026, 12, 1, 12, 0, tzinfo=timezone.utc), 4, 4, 4, 4, 0, None, "mock"),   # 17:30 IST
            ("N", datetime(2026, 12, 5, 4, 0, tzinfo=timezone.utc), 5, 5, 5, 5, 0, None, "mock")]    # Saturday
    df = clean_minutes(rows)
    assert df.height == 1 and df["close"][0] == 2                  # broker history beats live-built


def test_series_never_returns_an_unfinished_bar():
    m = datetime(2026, 12, 1, 4, 0, tzinfo=timezone.utc)
    s = Series([m, m + MIN], [Bar(m, 1, 1, 1, 1, 0), Bar(m + MIN, 2, 2, 2, 2, 0)])
    assert s.last_before(m + MIN).close == 1                       # bar m+1 still forming at m+1
    assert s.last_before(m + MIN + timedelta(seconds=59)).close == 1
    assert s.last_before(m + 2 * MIN).close == 2
    assert s.last_before(m) is None


def test_conditions():
    r = load_strategy_config().backtest.conditions
    bars = [Bar(datetime.now(timezone.utc), 100, 100.2, 99.9, 100.1, 0), Bar(datetime.now(timezone.utc), 100.1, 101, 100, 100.9, 0)]
    tags = classify(date(2026, 12, 1), bars, 99.4, 19, 19.5, ["2026-12-01"], r)
    assert {"trending_bullish", "high_volatility", "expiry_day", "gap_up"} <= set(tags)
    flat = [Bar(datetime.now(timezone.utc), 100, 100.2, 99.9, 100.05, 0)]
    assert "sideways" in classify(date(2026, 12, 2), flat, 100, 11, 11, [], r)


# ---- replay --------------------------------------------------------------------
def test_replay_trades_and_reports():
    out = Replay(make_history(), loose_cfg(), SYM, ["5m", "10m"]).run(DAYS[1], DAYS[-1])
    rows = trade_rows(out)
    assert rows, "loosened thresholds should produce trades"
    for t in rows:
        assert t["exit_ts"] is not None and t["exit_ts"] >= t["entry_ts"]
        assert t["entry_ts"] - datetime.fromisoformat(t["detail"]["decision_ts"]) >= timedelta(milliseconds=300)
        assert t["entry_ts"].astimezone(IST).date() == t["exit_ts"].astimezone(IST).date()   # intraday only
        assert t["charges"] > 0
    open_at_once = {}
    for tf, book in out.books.items():
        assert not book.open
        for t in book.trades:
            n = sum(1 for o in book.trades if o.entry_ts <= t.entry_ts < (o.exit_ts or t.entry_ts) and o is not t)
            open_at_once[tf] = max(open_at_once.get(tf, 0), n + 1)
    assert max(open_at_once.values()) <= 2                         # risk.max_positions
    res, _ = build(out, 1_000_000, "10m", oos_pct=34, wf_sessions=1, live_trades=[], data_sources=["synthetic"])
    assert {c["timeframe"] for c in res["comparison"]} == {"5m", "10m"}
    assert len(res["validation"]["by_timeframe"]["10m"]["walk_forward"]) == 3
    assert any("SYNTHETIC" in w for w in res["warnings"]) and res["sessions"][0]["conditions"] is not None
    assert res["timeframes"]["10m"]["summary"]["trades"] == sum(1 for r in rows if r["timeframe"] == "10m")


def test_no_look_ahead_future_data_changes_nothing():
    """Appending a later session (with wild prices) must not change any earlier decision or trade."""
    cfg = loose_cfg()
    short = Replay(make_history(DAYS[:3]), cfg, SYM, ["10m"]).run(DAYS[1], DAYS[2])
    full_h = make_history(DAYS)
    for s in full_h.series.values():                                 # make day 4 absurd
        for i, t in enumerate(s.ts):
            if t.astimezone(IST).date() == DAYS[3]:
                b = s.bars[i]
                s.bars[i] = Bar(b.ts, b.open * 3, b.high * 3, b.low * 3, b.close * 3, b.volume, b.oi)
    full = Replay(full_h, cfg, SYM, ["10m"]).run(DAYS[1], DAYS[3])
    key = lambda t: (t["entry_ts"], t["symbol"], t["qty"], t["entry_price"], t["exit_ts"], t["exit_price"], t["realized_pnl"])  # noqa: E731
    a = [key(t) for t in trade_rows(short)]
    b = [key(t) for t in trade_rows(full) if t["entry_ts"].astimezone(IST).date() <= DAYS[2]]
    assert a and a == b


def test_no_chain_history_means_no_trades_and_a_warning():
    h = make_history(DAYS[:2])
    h.chains = Chains()
    out = Replay(h, loose_cfg(), SYM, ["10m"]).run(DAYS[1], DAYS[1])
    assert trade_rows(out) == [] and out.coverage["with_chain"] == 0
    assert out.books["10m"].signals == 0 and out.coverage["blocked_by_data"] == out.coverage["decision_points"] > 0
    res, _ = build(out, 1_000_000, "10m")
    assert any("No option-chain history" in w for w in res["warnings"])


# ---- simulated book ----------------------------------------------------------------
def _row(bid, ask):
    return ChainRow(24000, "CE", (bid + ask) / 2, bid, ask, 5000, 5000, 1, 1, 12, 0.5, 0.001, -5, 10)


def test_book_fills_after_latency_and_stops_out():
    cfg = loose_cfg()
    book = SimBook(cfg, "10m", 75)
    T = datetime(2026, 12, 1, 5, 0, tzinfo=timezone.utc)
    q = {"v": _row(99.5, 100.0)}
    quote = lambda tok, ts: q["v"]   # noqa: E731
    d = {"entry_permitted": True, "direction": "CALL", "trigger": "close_10m", "classification": "A_PLUS",
         "condition": "BULLISH", "flags": [], "params": [], "ts": T.isoformat(),
         "contract": {"quote": {"token": "2026-12-08:24000:CE", "symbol": "NIFTY08DEC2624000CE"}}}
    book.on_decision(d, T, quote, False)
    book.on_snapshot(T + timedelta(milliseconds=100), quote)        # before latency: no fill
    assert not book.trades
    book.on_snapshot(T + timedelta(seconds=30), quote)
    t = book.trades[0]
    assert t.entry_price == pytest.approx(100.05) and t.initial_qty == 150
    q["v"] = _row(74.0, 74.5)
    book.on_snapshot(T + timedelta(seconds=60), quote)
    assert t.exit_reason == "stop_loss" and t.exit_price == pytest.approx(73.95)
    assert t.realized == pytest.approx((73.95 - 100.05) * 150 - t.charges)


def test_book_daily_limit_kill_and_next_day_reset():
    cfg = loose_cfg(daily_loss_limit_pct=1.0)
    book = SimBook(cfg, "10m", 75)
    T = datetime(2026, 12, 1, 5, 0, tzinfo=timezone.utc)
    q = {"v": _row(99.5, 100.0)}
    quote = lambda tok, ts: q["v"]   # noqa: E731
    d = {"entry_permitted": True, "direction": "CALL", "trigger": "close_10m", "flags": [], "params": [],
         "contract": {"quote": {"token": "2026-12-08:24000:CE", "symbol": "X"}}}
    book.on_decision(d, T, quote, False)
    book.on_snapshot(T + timedelta(seconds=1), quote)
    q["v"] = _row(1.0, 1.5)                                          # gap far through the stop
    book.on_snapshot(T + timedelta(seconds=2), quote)
    assert book.kill and not book.open
    book.on_decision(d, T + timedelta(minutes=10), quote, False)
    assert book.blocked.get("kill_switch") == 1
    book.new_day(date(2026, 12, 2))
    assert book.kill is None


# ---- full job on SQLite --------------------------------------------------------------
async def test_run_job_end_to_end(fresh_db):
    from sqlalchemy import select
    from app.backtest.service import QUEUE, run_job
    from app.db.models import BacktestRun, BacktestTrade, Candle, OptionChainSnapshot
    from app.db.session import SessionLocal
    h = make_history(DAYS[:3], chain_every=2)
    async with SessionLocal() as s:
        for sym, se in h.series.items():
            for b in se.bars:
                s.add(Candle(symbol=sym, timeframe="1m", ts=b.ts, open=b.open, high=b.high, low=b.low, close=b.close,
                             volume=b.volume, oi=b.oi, source="test"))
        for exp, (tss, snaps) in h.chains.by_expiry.items():
            for ts, rows in zip(tss, snaps):
                for (k, side), r in rows.items():
                    s.add(OptionChainSnapshot(ts=ts, expiry=exp, strike=k, side=side, ltp=r.ltp, bid=r.bid, ask=r.ask,
                                              bid_qty=r.bid_qty, ask_qty=r.ask_qty, volume=r.volume, oi=r.oi,
                                              iv=r.iv, delta=r.delta, gamma=r.gamma, theta=r.theta, vega=r.vega,
                                              source="synthetic"))
        cfg = loose_cfg()
        run = BacktestRun(name="t", params={"from": "2026-12-01", "to": "2026-12-02", "timeframes": ["10m"],
                                            "oos_pct": 50, "wf_sessions": 1},
                          config=cfg.model_dump(mode="json"), status="queued")
        s.add(run)
        await s.commit()
        rid = run.id
    r = fakeredis.aioredis.FakeRedis()
    await r.set("md:universe", json.dumps({"index": {"symbol": "Nifty 50"}, "vix": {"symbol": "India VIX"},
                                           "stocks": [{"name": "AAA", "symbol": "AAA-EQ"},
                                                      {"name": "BBB", "symbol": "BBB-EQ"}]}))
    await run_job(rid, r, SessionLocal)
    async with SessionLocal() as s:
        run = await s.get(BacktestRun, rid)
        assert run.status == "done", run.error
        n = len((await s.execute(select(BacktestTrade).where(BacktestTrade.run_id == rid))).scalars().all())
    res = run.results
    assert res["timeframes"]["10m"]["summary"]["trades"] == n and n > 0
    assert res["coverage"]["sessions"] == 2 and res["live_comparison"]["paper"]["trades"] == 0
    assert QUEUE == "backtest:queue"
