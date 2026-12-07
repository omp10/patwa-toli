"""Position sizing (SOW 10.2): lots limited by rupee risk, available capital and max lots."""
from dataclasses import dataclass

from app.strategy.config import Execution, Risk
from app.trading.costs import order_costs


@dataclass(frozen=True)
class Size:
    lots: int
    qty: int
    risk_per_lot: float
    capital_per_lot: float
    limited_by: str
    detail: str


def size_position(premium: float, lot: int, available_capital: float, r: Risk, ex: Execution,
                  stop_distance: float | None = None) -> Size:
    """`stop_distance` comes from the exit plan (ATR or premium %); without it the premium-% stop is used."""
    stop = premium - stop_distance if stop_distance is not None else premium * (1 - r.stop_loss_pct / 100)
    # round-trip costs per lot, estimated at entry and at the stop
    costs = order_costs("BUY", premium, lot, ex).total + order_costs("SELL", stop, lot, ex).total
    risk_per_lot = (premium - stop) * lot + costs
    capital_per_lot = premium * lot + order_costs("BUY", premium, lot, ex).total
    budget = r.capital * r.risk_per_trade_pct / 100
    by_risk = int(budget // risk_per_lot) if risk_per_lot > 0 else 0
    by_cap = int(available_capital // capital_per_lot) if capital_per_lot > 0 else 0
    by_freeze = ex.freeze_qty // lot
    limits = {"risk budget": by_risk, "available capital": by_cap, "max lots": r.max_lots, "freeze qty": by_freeze}
    limited_by = min(limits, key=limits.get)
    lots = max(min(limits.values()), 0)
    return Size(lots, lots * lot, round(risk_per_lot, 2), round(capital_per_lot, 2), limited_by,
                f"risk/lot {risk_per_lot:.0f} vs budget {budget:.0f}; capital/lot {capital_per_lot:.0f} vs "
                f"available {available_capital:.0f}; limited by {limited_by}")
