"""Transaction costs for NSE index options (SOW 9.3). Rates are configuration, not facts:
verify against the current NSE circulars, SEBI fees and your broker's tariff."""
from dataclasses import asdict, dataclass

from app.strategy.config import Execution


@dataclass(frozen=True)
class Costs:
    brokerage: float
    stt: float
    exchange: float
    sebi: float
    stamp: float
    gst: float

    @property
    def total(self) -> float:
        return round(self.brokerage + self.stt + self.exchange + self.sebi + self.stamp + self.gst, 2)

    def to_dict(self) -> dict:
        return {**asdict(self), "total": self.total}


def order_costs(side: str, price: float, qty: int, ex: Execution) -> Costs:
    """side: BUY or SELL. price = average fill premium per unit."""
    c = ex.charges
    turnover = price * qty
    brokerage = ex.brokerage_per_order if qty > 0 else 0.0
    stt = turnover * c.stt_sell_pct / 100 if side == "SELL" else 0.0
    exch = turnover * c.exchange_txn_pct / 100
    sebi = turnover * c.sebi_fee_pct / 100
    stamp = turnover * c.stamp_duty_buy_pct / 100 if side == "BUY" else 0.0
    gst = (brokerage + exch + sebi) * c.gst_pct / 100
    return Costs(*(round(v, 2) for v in (brokerage, stt, exch, sebi, stamp, gst)))
