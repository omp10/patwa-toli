"""Open-position management (SOW 10.3-10.5, EPS exits). Pure state machine: the service
feeds it quotes and decisions and executes the actions it returns."""
from dataclasses import asdict, dataclass
from datetime import datetime, time, timedelta

from app.marketdata.clock import IST
from app.strategy.config import Risk
from app.trading.exits import ExitPlan, plan_exits


@dataclass
class Position:
    trade_id: str
    symbol: str
    token: str
    direction: str            # CALL / PUT (we are always long the option)
    lot: int
    tick: float
    entry_price: float
    entry_ts: datetime
    qty_open: int
    initial_qty: int
    initial_stop: float
    stop: float
    target1: float
    target2: float
    high_water: float
    t1_done: bool = False
    trailing_active: bool = False

    @property
    def r(self) -> float:
        return self.entry_price - self.initial_stop

    def to_dict(self) -> dict:
        d = asdict(self)
        d["entry_ts"] = self.entry_ts.isoformat()
        return d


@dataclass(frozen=True)
class Action:
    kind: str                 # EXIT / MOVE_SL / NOTE
    reason: str
    qty: int = 0
    price: float | None = None   # new stop for MOVE_SL
    detail: str = ""


def _tick_round(x: float, tick: float) -> float:
    return round(round(x / tick) * tick, 2)


def open_position(trade_id: str, symbol: str, token: str, direction: str, lot: int, tick: float,
                  fill_price: float, qty: int, ts: datetime, r: Risk, plan: ExitPlan | None = None) -> Position:
    """Levels come from the exit plan (built from the fill price); see app.trading.exits."""
    plan = plan or plan_exits(fill_price, r)
    s, a, b = plan.levels(fill_price)
    stop = max(_tick_round(s, tick), tick)
    t1 = max(_tick_round(a, tick), _tick_round(fill_price + tick, tick))
    t2 = max(_tick_round(b, tick), t1)
    return Position(trade_id, symbol, token, direction, lot, tick, fill_price, ts, qty, qty, stop, stop, t1, t2,
                    fill_price)


def on_quote(p: Position, bid: float, now: datetime, r: Risk) -> list[Action]:
    """Evaluate one quote. Exits are judged on the BID (what we could sell at)."""
    acts: list[Action] = []
    if p.qty_open <= 0 or bid is None or bid <= 0:
        return acts
    p.high_water = max(p.high_water, bid)

    # 1) protective stop first
    if bid <= p.stop:
        reason = "trailing_stop" if p.trailing_active else "breakeven_stop" if (p.t1_done and p.stop >= p.entry_price) \
            else "stop_loss"
        return [Action("EXIT", reason, p.qty_open, detail=f"bid {bid} <= stop {p.stop}")]
    # 2) targets
    if bid >= p.target2:
        return [Action("EXIT", "target2", p.qty_open, detail=f"bid {bid} >= T2 {p.target2}")]
    if not p.t1_done and bid >= p.target1:
        p.t1_done = True
        part = int(p.initial_qty * r.t1_exit_pct / 100) // p.lot * p.lot
        if 0 < part < p.qty_open:
            acts.append(Action("EXIT", "target1_partial", part, detail=f"bid {bid} >= T1 {p.target1}"))
        else:
            acts.append(Action("NOTE", "target1_reached", detail="position too small to split; holding for T2"))
        if r.breakeven_after_t1 and p.stop < p.entry_price:
            p.stop = p.entry_price
            acts.append(Action("MOVE_SL", "breakeven", price=p.stop))
    # 3) trailing stop
    if p.r > 0 and p.high_water - p.entry_price >= r.trailing_activation_rr * p.r:
        if not p.trailing_active:
            p.trailing_active = True
            acts.append(Action("NOTE", "trailing_activated", detail=f"profit >= {r.trailing_activation_rr}R"))
        new = _tick_round(p.high_water - r.trail_distance_r * p.r, p.tick)
        if new > p.stop:
            p.stop = new
            acts.append(Action("MOVE_SL", "trailing", price=new))
    # 4) time-based and end-of-session exits
    if now - p.entry_ts >= timedelta(minutes=r.max_holding_minutes):
        acts.append(Action("EXIT", "time_exit", p.qty_open - sum(a.qty for a in acts if a.kind == "EXIT"),
                           detail=f"held {r.max_holding_minutes}m"))
    elif now.astimezone(IST).time() >= time.fromisoformat(r.square_off_time):
        acts.append(Action("EXIT", "session_end", p.qty_open - sum(a.qty for a in acts if a.kind == "EXIT"),
                           detail=f"square-off at {r.square_off_time}"))
    return [a for a in acts if a.kind != "EXIT" or a.qty > 0]


def on_decision(p: Position, decision: dict, r: Risk) -> Action | None:
    """Confirmed decisions can close a position: opposite signal, EPS reversal, market condition."""
    if p.qty_open <= 0 or not decision.get("trigger", "").startswith("close_"):
        return None
    bodies = [f.split(":", 1)[1] for f in decision.get("flags", []) if f.startswith("NO_TRADE:")]
    hit = [name for name in r.exit_on_flags if any(b.startswith(name) for b in bodies)]
    if hit:
        return Action("EXIT", "market_condition", p.qty_open, detail=", ".join(hit))
    opposite = "BEARISH" if p.direction == "CALL" else "BULLISH"
    if r.exit_on_opposite_signal and decision.get("condition") == opposite:
        return Action("EXIT", "opposite_signal", p.qty_open,
                      detail=f"{opposite.lower()} decision ({decision.get('classification')})")
    eps = next((x for x in decision.get("params", []) if x["parameter"] == "eps" and x["available"]), None)
    if eps:
        own, other = ("bullish_points", "bearish_points") if p.direction == "CALL" else ("bearish_points",
                                                                                         "bullish_points")
        if eps[other] > eps[own]:
            return Action("EXIT", "technical_reversal",
                          p.qty_open, detail=f"EPS now favours the other side ({eps[other]:.1f} vs {eps[own]:.1f})")
    return None
