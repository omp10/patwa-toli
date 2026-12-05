import math
from datetime import date, datetime, timedelta

import pytest

from app.brokers.base import Instrument, Tick
from app.brokers.mock import MockAdapter
from app.greeks.chain import GreeksParams, enrich_chain, implied_forward, option_price, years_to_expiry
from app.greeks.model import bounds, expected_move, greeks, implied_vol, price, theta_cost
from app.marketdata.clock import IST


def close(a, b, tol=1e-4):
    return abs(a - b) <= tol


def test_black_scholes_reference_values():
    # Hull / Haug textbook case: S=K=100, T=1, r=5%, sigma=20%
    c = greeks("CE", 100, 100, 1, 0.05, 0.2)
    p = greeks("PE", 100, 100, 1, 0.05, 0.2)
    assert close(c.price, 10.4506) and close(p.price, 5.5735)
    assert close(c.delta, 0.6368) and close(p.delta, 0.6368 - 1)
    assert close(c.gamma, 0.018762) and close(p.gamma, c.gamma, 1e-12)
    assert close(c.vega, 0.37524) and close(p.vega, c.vega, 1e-12)  # per vol point
    assert close(c.theta, -6.4140 / 365, 1e-5) and close(p.theta, -1.6579 / 365, 1e-5)  # per day


@pytest.mark.parametrize("b", [0.05, 0.0, 0.02])
def test_put_call_parity_any_carry(b):
    S, K, T, r = 24000, 24200, 7 / 365, 0.065
    c, p = price("CE", S, K, T, r, 0.13, b), price("PE", S, K, T, r, 0.13, b)
    assert close(c - p, S * math.exp((b - r) * T) - K * math.exp(-r * T), 1e-6)


def test_greeks_match_finite_differences():
    S, K, T, r, s = 24000, 24100, 5 / 365, 0.065, 0.14
    for side in ("CE", "PE"):
        g = greeks(side, S, K, T, r, s)
        h = 1.0
        d_fd = (price(side, S + h, K, T, r, s) - price(side, S - h, K, T, r, s)) / (2 * h)
        g_fd = (price(side, S + h, K, T, r, s) - 2 * price(side, S, K, T, r, s) + price(side, S - h, K, T, r, s)) / h**2
        v_fd = (price(side, S, K, T, r, s + 0.0001) - price(side, S, K, T, r, s - 0.0001)) / 0.0002 / 100
        t_fd = (price(side, S, K, T - 1 / 365, r, s) - price(side, S, K, T, r, s))
        assert close(g.delta, d_fd, 1e-5) and close(g.gamma, g_fd, 1e-6) and close(g.vega, v_fd, 1e-4)
        assert abs(g.theta - t_fd) / abs(t_fd) < 0.1  # 1-day finite step vs instantaneous


@pytest.mark.parametrize("K", [22500, 23500, 24000, 24500, 25500])
@pytest.mark.parametrize("days", [0.2, 2, 30])
def test_implied_vol_round_trip(K, days):
    S, r, T = 24000, 0.065, days / 365
    for side in ("CE", "PE"):
        for sigma in (0.08, 0.15, 0.45):
            px = price(side, S, K, T, r, sigma)
            if px - bounds(side, S, K, T, r)[0] < 0.05:   # no meaningful time value
                continue
            iv = implied_vol(side, px, S, K, T, r)
            assert iv is not None and abs(iv - sigma) < 1e-4, (side, sigma, iv)


def test_implied_vol_undefined_outside_bounds():
    S, K, T, r = 24000, 23000, 2 / 365, 0.065
    lo, hi = bounds("CE", S, K, T, r)
    assert implied_vol("CE", lo - 1, S, K, T, r) is None   # below intrinsic
    assert implied_vol("CE", hi + 1, S, K, T, r) is None
    assert implied_vol("PE", 0.0, S, K, T, r) is None


def test_expiry_time_and_helpers():
    exp = date(2026, 12, 8)
    assert close(years_to_expiry(exp, datetime(2026, 12, 8, 9, 30, tzinfo=IST)), 6 / 24 / 365, 1e-9)
    assert years_to_expiry(exp, datetime(2026, 12, 8, 16, 0, tzinfo=IST)) > 0  # floored, never 0
    assert close(expected_move(24000, 0.146, 365 * 24 * 60), 24000 * 0.146)
    g = greeks("CE", 24000, 24000, 2 / 365, 0.065, 0.14)
    assert close(theta_cost(g, 60), -g.theta / 24)


def test_option_price_mid_vs_ltp():
    t = Tick("1", datetime.now(IST), 100.0, "x", bid=99.0, ask=101.0)
    assert option_price(t, 5) == 100.0
    wide = Tick("1", datetime.now(IST), 100.0, "x", bid=80.0, ask=120.0)
    assert option_price(wide, 5) == 100.0 and option_price(Tick("1", t.ts, 97.0, "x", bid=80, ask=120), 5) == 97.0


def test_implied_forward_from_parity():
    S, r, T = 24000, 0.065, 7 / 365
    F_true = 24010.0
    b = math.log(F_true / S) / T
    pairs = {k: {"CE": price("CE", S, k, T, r, 0.13, b), "PE": price("PE", S, k, T, r, 0.13, b)}
             for k in (23900, 23950, 24000, 24050, 24100)}
    F, src = implied_forward(pairs, S, T, r, 3)
    assert src == "parity" and close(F, F_true, 1e-6)
    F2, src2 = implied_forward({}, S, T, r, 3)
    assert src2 == "carry" and F2 > S


async def test_enrich_chain_recovers_mock_smile():
    m = MockAdapter()
    insts = await m.instruments()
    expiries = sorted({i.expiry for i in insts if i.kind in ("CE", "PE")})
    exp = expiries[1]  # at least ~1 week out
    opts = [i for i in insts if i.kind in ("CE", "PE") and i.expiry == exp and abs(i.strike - 24000) <= 500]
    ticks = await m.snapshot(opts)
    pairs = list(zip(opts, ticks))
    out, meta = enrich_chain(pairs, m.spot, datetime.now(IST), GreeksParams(risk_free_rate=0.065))
    assert meta and meta.forward_source == "parity" and meta.failed == 0
    assert abs(meta.forward - m.spot * math.exp(0.065 * meta.t_years)) < 2
    for (k, side), g in out.items():
        assert abs(g.iv - m.smile_vol(k) * 100) < 0.3, (k, side, g.iv)
        assert (0 < g.delta < 1) if side == "CE" else (-1 < g.delta < 0)
        assert g.gamma > 0 and g.theta < 0 and g.vega > 0
    # OTM policy: both sides of a strike share one IV
    assert out[(24000.0, "CE")].iv == out[(24000.0, "PE")].iv
    assert abs(meta.atm_iv - m.vix) < 0.3


def test_enrich_empty():
    assert enrich_chain([], 24000, datetime.now(IST)) == ({}, None)
    inst = Instrument("1", "X", "NIFTY", "NFO", "CE", (datetime.now(IST) + timedelta(days=7)).date(), 24000.0, 75, 0.05)
    out, meta = enrich_chain([(inst, Tick("1", datetime.now(IST), 0.0, "x"))], 24000, datetime.now(IST))
    assert out == {} and meta.failed == 1
