"""Risk Management Engine (SOW 10). Independent of the analytical and decision engines:
a trading signal can never override these rules."""
from dataclasses import dataclass, field
from datetime import datetime, time, timedelta

from app.marketdata.clock import IST
from app.strategy.config import Risk


@dataclass(frozen=True)
class OpenPos:
    trade_id: str
    symbol: str
    direction: str          # CALL / PUT
    outlay: float           # premium paid for the open quantity
    unrealized: float


@dataclass
class RiskState:
    now: datetime
    realized_today: float = 0.0
    open_positions: list[OpenPos] = field(default_factory=list)
    consecutive_losses: int = 0
    last_loss_at: datetime | None = None
    kill_switch: bool = False
    kill_reason: str | None = None
    data_blocked: bool = False

    @property
    def unrealized(self) -> float:
        return sum(p.unrealized for p in self.open_positions)

    @property
    def day_pnl(self) -> float:
        return self.realized_today + self.unrealized

    @property
    def capital_in_use(self) -> float:
        return sum(p.outlay for p in self.open_positions)


@dataclass
class Verdict:
    allowed: bool
    failures: list[tuple[str, str]]
    available_capital: float


def daily_loss_limit(r: Risk) -> float:
    return r.capital * r.daily_loss_limit_pct / 100


def daily_limit_breached(s: RiskState, r: Risk) -> bool:
    return s.day_pnl <= -daily_loss_limit(r)


def available_capital(s: RiskState, r: Risk) -> float:
    cap_limit = r.capital * r.max_capital_use_pct / 100 - s.capital_in_use
    cash = r.capital + s.realized_today - s.capital_in_use
    return max(min(cap_limit, cash), 0.0)


def check_entry(direction: str, symbol: str, s: RiskState, r: Risk) -> Verdict:
    f: list[tuple[str, str]] = []
    if s.kill_switch:
        f.append(("kill_switch", s.kill_reason or "kill switch active"))
    if s.data_blocked:
        f.append(("market_data", "data-quality layer is blocking new entries"))
    if daily_limit_breached(s, r):
        f.append(("daily_loss_limit", f"day P&L {s.day_pnl:.0f} <= -{daily_loss_limit(r):.0f}"))
    t = s.now.astimezone(IST).time()
    start, end = (time.fromisoformat(x) for x in r.entry_window)
    if not (start <= t < end):
        f.append(("entry_window", f"{t:%H:%M} outside {r.entry_window[0]}-{r.entry_window[1]}"))
    if len(s.open_positions) >= r.max_positions:
        f.append(("max_positions", f"{len(s.open_positions)} open (max {r.max_positions})"))
    if not r.allow_duplicate_entry:
        if any(p.symbol == symbol for p in s.open_positions):
            f.append(("duplicate_contract", f"already holding {symbol}"))
        elif any(p.direction == direction for p in s.open_positions):
            f.append(("duplicate_direction", f"already holding a {direction}"))
    if not r.averaging_down and any(p.symbol == symbol and p.unrealized < 0 for p in s.open_positions):
        f.append(("averaging_down", f"{symbol} is in loss; adding is disabled"))
    if s.consecutive_losses >= r.consecutive_loss_cooldown and s.last_loss_at:
        until = s.last_loss_at + timedelta(minutes=r.cooldown_minutes)
        if s.now < until:
            f.append(("loss_cooldown", f"{s.consecutive_losses} losses in a row; paused until "
                                       f"{until.astimezone(IST):%H:%M}"))
    avail = available_capital(s, r)
    if avail <= 0:
        f.append(("capital", "no capital available"))
    # de-duplicate rule names while keeping order
    seen, uniq = set(), []
    for rule, d in f:
        if rule not in seen:
            seen.add(rule)
            uniq.append((rule, d))
    return Verdict(not uniq, uniq, avail)
