from datetime import datetime, timedelta, timezone

from app.brokers.base import Bar
from app.candles.builder import CandleSet, MinuteBuilder, Resampler, bucket_end, bucket_start
from app.indicators.engine import IndicatorEngine, IndicatorParams
from app.indicators.streaming import EMA, WMA, SessionVWAP
from app.marketdata.clock import IST
from app.mtf.engine import combine, view


def ist(h, m, s=0, day=4):
    return datetime(2026, 12, day, h, m, s, tzinfo=IST).astimezone(timezone.utc)


def bar(ts, o, h, l, c, v=100):
    return Bar(ts, o, h, l, c, v)


# ---- session buckets ----------------------------------------------------------
def test_buckets_align_to_0915_and_cut_at_1530():
    assert bucket_start(ist(9, 27), 10) == ist(9, 25)
    assert bucket_start(ist(9, 14, 59), 1) is None
    assert bucket_start(ist(15, 30), 1) is None
    assert bucket_start(ist(10, 2), 15) == ist(10, 0)
    last = bucket_start(ist(15, 27), 10)
    assert last == ist(15, 25) and bucket_end(last, 10) == ist(15, 30)


# ---- tick -> 1m -------------------------------------------------------------------
def test_minute_builder_ohlc_volume_late_ticks_and_flush():
    mb = MinuteBuilder(grace_s=2)
    assert mb.on_tick(ist(9, 15, 5), 100, 1000) == []
    mb.on_tick(ist(9, 15, 30), 102, 1100)
    mb.on_tick(ist(9, 15, 50), 99, 1300)
    [b] = mb.on_tick(ist(9, 16, 1), 101, 1350)
    assert (b.ts, b.open, b.high, b.low, b.close, b.volume) == (ist(9, 15), 100, 102, 99, 99, 300)
    assert mb.on_tick(ist(9, 15, 55), 500, 1400) == [] and mb.late_ticks == 1
    assert mb.flush(ist(9, 17, 1)) == []           # inside grace period
    [b2] = mb.flush(ist(9, 17, 3))
    assert b2.ts == ist(9, 16) and b2.volume == 50 and b2.close == 101


def test_index_ticks_without_volume():
    mb = MinuteBuilder()
    mb.on_tick(ist(9, 15, 5), 24000)
    [b] = mb.on_tick(ist(9, 16), 24010)
    assert b.volume == 0


# ---- 1m -> higher -----------------------------------------------------------------
def test_resampler_closes_on_final_minute():
    r = Resampler(10)
    out = []
    for i in range(10):
        out += r.on_bar(bar(ist(9, 15) + timedelta(minutes=i), 100 + i, 101 + i, 99 + i, 100.5 + i, 10))
    [b] = out
    assert (b.ts, b.open, b.high, b.low, b.close, b.volume) == (ist(9, 15), 100, 110, 99, 109.5, 100)


def test_resampler_partial_last_bucket_and_flush_on_gap():
    r = Resampler(10)
    out = []
    for i in range(5):  # 15:25..15:29
        out += r.on_bar(bar(ist(15, 25) + timedelta(minutes=i), 1, 2, 0.5, 1.5))
    assert len(out) == 1 and out[0].ts == ist(15, 25)
    r2 = Resampler(10)
    for i in range(9):  # 09:15..09:23, 09:24 never arrives
        assert r2.on_bar(bar(ist(9, 15) + timedelta(minutes=i), 1, 2, 0.5, 1.5)) == []
    assert r2.flush(ist(9, 25, 1)) == []
    assert len(r2.flush(ist(9, 25, 3))) == 1


def test_candleset_emits_every_timeframe():
    cs = CandleSet()
    got: dict[str, int] = {}
    for i in range(30):  # 09:15..09:44
        for tf, _ in cs.on_minute_bar(bar(ist(9, 15) + timedelta(minutes=i), 1, 2, 0.5, 1.5)):
            got[tf] = got.get(tf, 0) + 1
    assert got == {"1m": 30, "3m": 10, "5m": 6, "10m": 3, "15m": 2, "30m": 1}   # 1h / 4h still open


# ---- indicators ---------------------------------------------------------------------
def test_wma_ema_vwap():
    w = WMA(3)
    assert w.update(1) is None and w.update(2) is None
    assert abs(w.update(3) - 14 / 6) < 1e-12
    e = EMA(3)
    assert [e.update(x) for x in (1, 2, 3)] == [None, None, 2.0]
    assert e.update(4) == 3.0
    v = SessionVWAP()
    v.update(ist(9, 15).date(), 10, 10, 10, 100)
    assert v.update(ist(9, 16).date(), 20, 20, 20, 100) == 15
    assert v.update(ist(9, 15, day=5).date(), 30, 30, 30, 10) == 30   # new session resets
    assert v.update(ist(9, 16, day=5).date(), 1, 1, 1, 0) == 30


def test_relative_volume_uses_previous_bars_only():
    eng = IndicatorEngine(IndicatorParams(volume_sma=2))
    eng.update(bar(ist(9, 15), 1, 2, 0.5, 1.5, 10))
    s = eng.update(bar(ist(9, 16), 1, 2, 0.5, 1.5, 20))
    assert s.rel_volume is None
    s = eng.update(bar(ist(9, 17), 1, 2, 0.5, 1.5, 30))
    assert s.vol_sma == 15 and s.rel_volume == 2


def test_candle_anatomy():
    eng = IndicatorEngine()
    s = eng.update(bar(ist(9, 15), 100, 110.5, 99.5, 110))     # strong green, tiny upper wick
    assert s.direction == 1 and s.bullish_candle and not s.bearish_candle
    s = eng.update(bar(ist(9, 16), 110, 120, 105, 111))        # long upper wick: not a confirmation
    assert s.direction == 1 and not s.bullish_candle and s.closes_above_prev_high
    s = eng.update(bar(ist(9, 17), 111, 111.2, 100, 100.5))
    assert s.bearish_candle and s.closes_below_prev_low


def test_swings_bos_sweep_without_repainting():
    eng = IndicatorEngine(IndicatorParams(swing_k=1))
    t0 = ist(9, 15)
    m = lambda i: t0 + timedelta(minutes=i)  # noqa: E731
    eng.update(bar(m(0), 10, 11, 9, 10))
    s = eng.update(bar(m(1), 10, 15, 9.5, 12))   # the swing high forms here…
    assert s.swing_high is None                  # …but cannot be known yet
    s = eng.update(bar(m(2), 12, 12.5, 8, 11))
    s = eng.update(bar(m(3), 11, 13, 10, 12))
    assert s.swing_high == 15 and s.bos == 0
    s = eng.update(bar(m(4), 12, 15.5, 11, 14))  # wick above 15, close below -> bearish sweep
    assert s.sweep == -1 and s.bos == 0
    s = eng.update(bar(m(5), 14, 16.5, 13.5, 16))  # close above 15 -> bullish BOS
    assert s.bos == 1
    s = eng.update(bar(m(6), 16, 17, 15, 16.5))  # same level is not broken twice
    assert s.bos == 0


# ---- multi-timeframe ------------------------------------------------------------------
def _ready_engine(prices, vols=None):
    eng = IndicatorEngine(IndicatorParams(wma_fast=2, wma_slow=3, ema_trend=3, volume_sma=2))
    for i, p in enumerate(prices):
        o = p - 1 if prices[-1] >= prices[0] else p + 1
        eng.update(bar(ist(9, 15) + timedelta(minutes=i), o, max(o, p) + 0.1, min(o, p) - 0.1, p,
                       (vols or [100] * len(prices))[i]))
    return eng.last


def test_mtf_views_and_alignment():
    up, down = _ready_engine([10, 11, 12, 13, 14, 15]), _ready_engine([15, 14, 13, 12, 11, 10])
    fut_up = _ready_engine([10, 11, 12, 13, 14, 15], [100, 100, 100, 100, 100, 300])
    assert up.ready
    v_up = view("10m", up, fut_up)
    assert v_up.trend == "BULLISH" and v_up.above_vwap and v_up.volume_supportive
    assert view("5m", down, None).trend == "BEARISH"
    assert view("1m", None, None).trend == "WARMING_UP"
    st = combine({"5m": view("5m", down, None), "10m": v_up, "15m": view("15m", up, fut_up)}, "10m", "15m")
    assert st.aligned_direction == "BULLISH" and st.conflicts == ["5m"] and st.higher_supportive_bull
    st2 = combine({"10m": v_up, "15m": view("15m", down, None)}, "10m", "15m")
    assert st2.aligned_direction == "NEUTRAL" and not st2.higher_supportive_bull
