"""Option pricing and Greeks (SOW Parameters 04-07).

Generalized Black-Scholes-Merton (Haug) with cost of carry b, so the same formulas work
for index options priced off an implied forward: b = ln(F/S) / T.
  b = r      -> Black-Scholes on a non-dividend underlying
  b = r - q  -> continuous dividend yield
  b = 0      -> Black-76 on a future
Units returned:
  delta  per 1 point of spot           gamma  per 1 point of spot
  theta  premium change per CALENDAR day (negative for long options)
  vega   premium change per 1 vol POINT (sigma 0.15 -> 0.16)
Pure Python (math only) so it runs anywhere and is deterministic.
"""
import math
from dataclasses import dataclass
from typing import Literal

Side = Literal["CE", "PE"]
SQRT2PI = math.sqrt(2 * math.pi)
MIN_T = 1 / (365 * 24 * 60)  # one minute, avoids division by zero at expiry


def n_pdf(x: float) -> float:
    return math.exp(-0.5 * x * x) / SQRT2PI


def n_cdf(x: float) -> float:
    return 0.5 * (1 + math.erf(x / math.sqrt(2)))


@dataclass(frozen=True)
class Greeks:
    price: float
    delta: float
    gamma: float
    theta: float
    vega: float
    iv: float


def _d1d2(S: float, K: float, T: float, b: float, sigma: float) -> tuple[float, float]:
    vt = sigma * math.sqrt(T)
    d1 = (math.log(S / K) + (b + 0.5 * sigma * sigma) * T) / vt
    return d1, d1 - vt


def price(side: Side, S: float, K: float, T: float, r: float, sigma: float, b: float | None = None) -> float:
    b = r if b is None else b
    T = max(T, MIN_T)
    d1, d2 = _d1d2(S, K, T, b, sigma)
    carry, disc = math.exp((b - r) * T), math.exp(-r * T)
    if side == "CE":
        return S * carry * n_cdf(d1) - K * disc * n_cdf(d2)
    return K * disc * n_cdf(-d2) - S * carry * n_cdf(-d1)


def greeks(side: Side, S: float, K: float, T: float, r: float, sigma: float, b: float | None = None) -> Greeks:
    b = r if b is None else b
    T = max(T, MIN_T)
    d1, d2 = _d1d2(S, K, T, b, sigma)
    carry, disc = math.exp((b - r) * T), math.exp(-r * T)
    pdf, sq = n_pdf(d1), math.sqrt(T)
    gamma = carry * pdf / (S * sigma * sq)
    vega = S * carry * pdf * sq
    common = -S * carry * pdf * sigma / (2 * sq)
    if side == "CE":
        delta = carry * n_cdf(d1)
        theta = common - (b - r) * S * carry * n_cdf(d1) - r * K * disc * n_cdf(d2)
        p = S * carry * n_cdf(d1) - K * disc * n_cdf(d2)
    else:
        delta = carry * (n_cdf(d1) - 1)
        theta = common + (b - r) * S * carry * n_cdf(-d1) + r * K * disc * n_cdf(-d2)
        p = K * disc * n_cdf(-d2) - S * carry * n_cdf(-d1)
    return Greeks(price=p, delta=delta, gamma=gamma, theta=theta / 365, vega=vega / 100, iv=sigma)


def bounds(side: Side, S: float, K: float, T: float, r: float, b: float | None = None) -> tuple[float, float]:
    """No-arbitrage price range: (discounted intrinsic, upper bound)."""
    b = r if b is None else b
    T = max(T, MIN_T)
    fwd_s = S * math.exp((b - r) * T)   # PV of forward
    pv_k = K * math.exp(-r * T)
    if side == "CE":
        return max(fwd_s - pv_k, 0.0), fwd_s
    return max(pv_k - fwd_s, 0.0), pv_k


def implied_vol(side: Side, target: float, S: float, K: float, T: float, r: float, b: float | None = None,
                lo: float = 1e-4, hi: float = 5.0, tol: float = 1e-6, max_iter: int = 100) -> float | None:
    """Newton-Raphson with bisection safeguard. None when the price is outside no-arbitrage bounds
    or carries no time value (IV is then undefined, not zero)."""
    T = max(T, MIN_T)
    low_b, high_b = bounds(side, S, K, T, r, b)
    if not (low_b + 1e-9 < target < high_b):
        return None
    if price(side, S, K, T, r, hi, b) < target or price(side, S, K, T, r, lo, b) > target:
        return None
    # Brenner-Subrahmanyam starting point, clamped into the bracket
    sigma = min(max(math.sqrt(2 * math.pi / T) * target / S, 0.05), 2.0)
    for _ in range(max_iter):
        p = price(side, S, K, T, r, sigma, b)
        diff = p - target
        if abs(diff) < tol:
            return sigma
        if diff > 0:
            hi = sigma
        else:
            lo = sigma
        v = greeks(side, S, K, T, r, sigma, b).vega * 100  # per 1.0 sigma
        nxt = sigma - diff / v if v > 1e-10 else None
        sigma = nxt if nxt is not None and lo < nxt < hi else (lo + hi) / 2
    return sigma if abs(price(side, S, K, T, r, sigma, b) - target) < 1e-3 else None


# ---- helpers for the Theta / Vega / contract-selection parameters ------------------
def expected_move(S: float, sigma: float, minutes: float) -> float:
    """1-standard-deviation move in points over a holding period (calendar time)."""
    return S * sigma * math.sqrt(minutes / (365 * 24 * 60))


def theta_cost(g: Greeks, minutes: float) -> float:
    """Approximate premium lost to time decay over a holding period (positive number)."""
    return -g.theta * minutes / (24 * 60)
