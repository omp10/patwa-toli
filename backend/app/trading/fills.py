"""Simulated order execution (SOW 9.2, 9.3). Never assumes a fill at LTP:
a BUY walks the ask side of the order book, a SELL walks the bid side, then pays
`slippage_ticks` extra. Quantity beyond the visible book is not filled (partial fill)."""
from dataclasses import dataclass, field

from app.strategy.config import Execution
from app.trading.costs import Costs, order_costs


@dataclass(frozen=True)
class Level:
    price: float
    qty: int


@dataclass
class Fill:
    status: str                 # FILLED / PARTIAL / REJECTED
    requested_qty: int
    filled_qty: int
    avg_price: float | None
    slippage: float             # vs best price, per unit (always >= 0 = cost to us)
    costs: Costs | None
    reason: str | None = None
    levels_used: list[tuple[float, int]] = field(default_factory=list)


def simulate(side: str, qty: int, book: list[Level], tick: float, lot: int, ex: Execution,
             fallback_price: float | None = None) -> Fill:
    """book: ask levels for BUY (best first), bid levels for SELL (best first).
    If the book is empty but `fallback_price` exists (e.g. index-only feed), fill there plus slippage."""
    if qty <= 0 or qty % lot:
        return Fill("REJECTED", qty, 0, None, 0, None, f"quantity {qty} is not a positive multiple of lot {lot}")
    if qty > ex.freeze_qty:
        return Fill("REJECTED", qty, 0, None, 0, None, f"quantity {qty} above freeze limit {ex.freeze_qty}")
    levels = [lv for lv in book if lv.price > 0 and lv.qty > 0]
    if not levels:
        if fallback_price is None or fallback_price <= 0:
            return Fill("REJECTED", qty, 0, None, 0, None, "no quotes on the " + ("ask" if side == "BUY" else "bid"))
        levels = [Level(fallback_price, qty)]
    remaining, cost, used = qty, 0.0, []
    for lv in levels:
        take = min(remaining, lv.qty)
        cost += take * lv.price
        used.append((lv.price, take))
        remaining -= take
        if remaining == 0:
            break
    filled = qty - remaining
    filled -= filled % lot                       # exchange fills whole lots only in this model
    if filled == 0:
        return Fill("REJECTED", qty, 0, None, 0, None, "order book too thin for one lot")
    if remaining and not ex.allow_partial_fills:
        return Fill("REJECTED", qty, 0, None, 0, None, f"only {qty - remaining} available, partial fills disabled")
    # re-price exactly the filled quantity
    left, cost, used2 = filled, 0.0, []
    for price, q in used:
        take = min(left, q)
        cost += take * price
        used2.append((price, take))
        left -= take
        if not left:
            break
    avg = cost / filled
    sign = 1 if side == "BUY" else -1
    avg = max(round(avg + sign * ex.slippage_ticks * tick, 2), tick)
    best = levels[0].price
    slip = round((avg - best) * sign, 2)
    status = "FILLED" if filled == qty else "PARTIAL"
    return Fill(status, qty, filled, avg, slip, order_costs(side, avg, filled, ex), None, used2)
