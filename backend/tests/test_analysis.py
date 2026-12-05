from dataclasses import replace
from datetime import datetime, time, timedelta

from app.analysis.engine import run
from app.analysis.inputs import AnalysisInputs, ContractQuote, StockInput
from app.analysis.params import eps, heavyweights, india_vix, open_interest
from app.analysis.selection import select
from app.analysis.types import PARAMETERS, Reading, band, ramp
from app.greeks.chain import years_to_expiry
from app.greeks.model import greeks
from app.marketdata.clock import IST
from app.strategy.config import load_strategy_config

CFG = load_strategy_config()
NOW = datetime(2026, 12, 3, 11, 0, tzinfo=IST)   # Thursday
EXPIRY = (NOW + timedelta(days=5)).date()


def make_chain(spot=24000.0, iv=0.13, expiry=EXPIRY, now=NOW, over=None):
    over = over or {}
    T = years_to_expiry(expiry, now)
    chain = {}
    for i in range(-10, 11):
        k = 24000.0 + 50 * i
        for side in ("CE", "PE"):
            g = greeks(side, spot, k, T, 0.065, iv)
            px = round(max(g.price, 0.05), 2)
            q = ContractQuote(f"{k}{side}", f"NIFTY{int(k)}{side}", k, side, expiry, 75, px, round(px - 0.1, 2),
                              round(px + 0.1, 2), 1500, 1500, 500_000, 2_000_000, iv * 100, g.delta, g.gamma,
                              g.theta, g.vega)
            chain[(k, side)] = replace(q, **over.get((k, side), {}))
    return chain


def inputs(**kw) -> AnalysisInputs:
    base = dict(now=NOW, timeframe="10m", spot=24000.0, strike_step=50.0, expiry=EXPIRY, chain=make_chain(),
                realized_vol=0.12, atm_iv=13.0, atm_iv_then=13.2, vix=13.5, vix_prev_close=13.3)
    base.update(kw)
    return AnalysisInputs(**base)


# ---- helpers -------------------------------------------------------------------
def test_ramp_band_and_reading_math():
    assert ramp(5, 0, 10) == 0.5 and ramp(-1, 0, 10) == 0 and ramp(11, 0, 10) == 1
    assert band(0.5, 0.45, 0.6, 0.1) == 1 and abs(band(0.65, 0.45, 0.6, 0.1) - 0.5) < 1e-9
    from app.analysis.types import Evidence
    r = Reading.from_evidence("x", [Evidence("a", 1, 3, ""), Evidence("b", -0.5, 1, "")])
    assert r.bullish == 0.75 and r.bearish == 0.125


# ---- contract selection ---------------------------------------------------------
def test_atm_selected_when_healthy():
    x = inputs()
    for side in ("CE", "PE"):
        s = select(side, x, CFG.contract, CFG.risk)
        assert s.chosen is s.atm and s.chosen.moneyness == "ATM" and s.chosen.quote.strike == 24000
        assert s.chosen.passed and s.chosen.suitability > 70 and s.chosen.lots_by_budget >= 1
        assert s.chosen.premium == s.chosen.quote.ask       # buyer pays the ask


def test_itm_used_when_atm_spread_too_wide():
    chain = make_chain(over={(24000.0, "CE"): {"bid": 100.0, "ask": 110.0}})
    s = select("CE", inputs(chain=chain), CFG.contract, CFG.risk)
    assert s.chosen and s.chosen.moneyness.startswith("ITM") and s.chosen.quote.strike < 24000
    assert "spread" in s.reason


def test_no_contract_when_illiquid():
    chain = {k: replace(q, volume=10, oi=100) for k, q in make_chain().items()}
    s = select("PE", inputs(chain=chain), CFG.contract, CFG.risk)
    assert s.chosen is None and "liquidity" in s.reason


def test_premium_must_fit_risk_budget():
    tiny = CFG.risk.model_copy(update={"capital": 50_000})
    s = select("CE", inputs(), CFG.contract, tiny)
    assert s.chosen is None and "premium" in s.atm.failed


def test_expiry_day_cutoff():
    late = datetime.combine(NOW.date(), time(14, 0), tzinfo=IST)
    x = inputs(now=late, expiry=NOW.date(), chain=make_chain(expiry=NOW.date(), now=late))
    s = select("CE", x, CFG.contract, CFG.risk)
    assert s.chosen is None and "expiry" in s.atm.failed


# ---- open interest -----------------------------------------------------------------
def test_oi_classification():
    assert open_interest.classify(+1, +10) == "long_buildup"
    assert open_interest.classify(-1, +10) == "short_buildup"
    assert open_interest.classify(+1, -10) == "short_covering"
    assert open_interest.classify(-1, -10) == "long_unwinding"
    assert open_interest.classify(0, 10) is None


def _oi_scenario(writing_side: str):
    prev = make_chain()
    now = dict(prev)
    for k in (23900.0, 23950.0, 24000.0, 24050.0, 24100.0):
        q = prev[(k, writing_side)]
        now[(k, writing_side)] = replace(q, oi=q.oi + 400_000, ltp=q.ltp - 5)   # OI up, premium down
    fut = (+20.0, +150_000) if writing_side == "PE" else (-20.0, +150_000)
    return inputs(chain=now, chain_prev=prev, fut_price_change=fut[0], fut_oi_change=fut[1])


def test_put_writing_and_long_buildup_is_bullish():
    r = open_interest.analyse(_oi_scenario("PE"), CFG.analysis.oi)
    assert r.available and r.bullish > 0.6 and r.bearish < 0.2
    assert r.details["futures"] == "long_buildup"
    assert {f["type"] for f in r.details["flows"]} == {"short_buildup"}


def test_call_writing_and_short_buildup_is_bearish():
    r = open_interest.analyse(_oi_scenario("CE"), CFG.analysis.oi)
    assert r.bearish > 0.6 and r.bullish < 0.2


def test_oi_unavailable_without_history():
    assert not open_interest.analyse(inputs(chain={}), CFG.analysis.oi).available
    r = open_interest.analyse(inputs(), CFG.analysis.oi)   # one snapshot, no futures
    assert not r.available and r.details["pcr"] is not None


# ---- heavyweights -------------------------------------------------------------------
def stocks(n=12, up=10, weight=5.0, big=None):
    out = []
    for i in range(n):
        rising = i < up
        out.append(StockInput(f"S{i}", weight if big is None or i != 0 else big, 101 if rising else 99, 100,
                              100, 101 if rising else 99, 2 if rising else 1, 1 if rising else 2, 1.8))
    return out


def test_heavyweights_broad_participation_is_bullish():
    r = heavyweights.analyse(inputs(stocks=stocks()), CFG.analysis.heavyweights)
    assert r.available and r.bullish > 0.6 and r.bullish > r.bearish
    assert r.details["advancers"] == 10 and not r.flags


def test_heavyweights_single_stock_and_missing_weights():
    s = stocks(up=1, big=500.0)
    s[0] = replace(s[0], ltp=110)   # one dominant stock rallies, others fall
    r = heavyweights.analyse(inputs(stocks=s), CFG.analysis.heavyweights)
    assert any(f.startswith("RISK:single_stock_driven") for f in r.flags)
    r2 = heavyweights.analyse(inputs(stocks=stocks(weight=None)), CFG.analysis.heavyweights)
    assert "RISK:equal_weights_used" in r2.flags
    assert not heavyweights.analyse(inputs(stocks=stocks(n=5)), CFG.analysis.heavyweights).available


# ---- VIX ------------------------------------------------------------------------------
def test_vix_is_not_directional_and_flags_extremes():
    r = india_vix.analyse(inputs(), CFG.analysis.vix)
    assert r.bullish == r.bearish == 1.0
    r = india_vix.analyse(inputs(vix=40), CFG.analysis.vix)
    assert any(f.startswith("NO_TRADE:vix_abnormal") for f in r.flags) and r.bullish < 0.5
    r = india_vix.analyse(inputs(vix_window_change_pct=12), CFG.analysis.vix)
    assert "RISK:vix_spike" in r.flags and r.bullish == r.bearish < 1


# ---- EPS ------------------------------------------------------------------------------
def snap(**kw):
    d = dict(ts=NOW.isoformat(), ready=True, open=24000, high=24060, low=23995, close=24055, direction=1,
             wma_fast=24040, wma_slow=24020, ema_trend=23950, vwap=None, rel_volume=None,
             bullish_candle=True, bearish_candle=False, closes_above_prev_high=True, closes_below_prev_low=False,
             bos=1, sweep=0)
    d.update(kw)
    return d


def test_eps_bullish_setup():
    fut = snap(close=24100, vwap=24050, rel_volume=1.6)
    mtf = {"higher": "15m", "views": {"15m": {"trend": "BULLISH"}}}
    r = eps.analyse(inputs(nifty=snap(), future=fut, mtf=mtf), CFG.analysis.eps)
    assert r.bullish == 1.0 and r.bearish == 0.0
    assert set(r.details["met_bull"]) == set(CFG.analysis.eps.weights)


def test_eps_bearish_and_warming_up():
    bear = snap(close=23900, direction=-1, wma_fast=23950, wma_slow=24000, ema_trend=24100,
                bullish_candle=False, bearish_candle=True, closes_above_prev_high=False,
                closes_below_prev_low=True, bos=-1)
    r = eps.analyse(inputs(nifty=bear, future=snap(close=23950, vwap=24000, rel_volume=1.2, direction=-1),
                           mtf={"higher": "15m", "views": {"15m": {"trend": "NEUTRAL"}}}), CFG.analysis.eps)
    assert r.bearish == 1.0 and r.bullish == CFG.analysis.eps.weights["higher_tf"]  # neutral HTF supports both
    assert not eps.analyse(inputs(nifty=snap(ready=False)), CFG.analysis.eps).available


# ---- engine ---------------------------------------------------------------------------
def test_engine_runs_all_parameters():
    res = run(inputs(nifty=snap(), stocks=stocks(), data_blocked=True), CFG)
    assert list(res.readings) == PARAMETERS
    assert res.flags[0] == "NO_TRADE:data_quality"
    for p in ("delta", "gamma", "theta", "vega", "atm_itm"):
        r = res.readings[p]
        assert r.available and 0 < r.bullish <= 1 and 0 < r.bearish <= 1, p
    assert res.selections["CE"].chosen and res.selections["PE"].chosen
    d = res.to_dict()
    assert d["summary"]["unavailable"].keys() == {"open_interest"}
    import json
    json.dumps(d)  # must be storable
