"""Simulated paper book for backtests.

Same order of operations as the live TraderService (app/trading/service.py) and the same pure
modules for every rule: check_entry (risk), size_position, simulate (fills), open_position /
on_quote / on_decision (stops, targets, trailing, time, session, technical exits). Only the I/O
differs: quotes come from historical option-chain snapshots instead of Redis ticks.
"""
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

from app.backtest.history import ChainRow
from app.marketdata.clock import IST
from app.strategy.config import StrategyConfig
from app.trading import position as pm
from app.trading.fills import Level, simulate
from app.trading.risk import OpenPos, RiskState, check_entry, daily_limit_breached, daily_loss_limit
from app.trading.exits import plan_exits
from app.trading.sizing import size_position


@dataclass
class SimTrade:
    id: int
    timeframe: str
    symbol: str
    token: str                 # "expiry:strike:side"
    direction: str
    expiry: str
    strike: float
    side: str
    lot: int
    pos: pm.Position
    entry_ts: datetime
    entry_price: float
    initial_qty: int
    initial_stop: float
    decision: dict
    gross: float = 0.0
    charges: float = 0.0
    exits: list[dict] = field(default_factory=list)
    exit_ts: datetime | None = None
    exit_reason: str | None = None

    @property
    def realized(self) -> float:
        return self.gross - self.charges

    @property
    def closed(self) -> bool:
        return self.exit_ts is not None

    @property
    def exit_price(self) -> float | None:
        q = sum(e["qty"] for e in self.exits)
        return round(sum(e["price"] * e["qty"] for e in self.exits) / q, 2) if q else None


@dataclass
class Pending:
    decision: dict
    not_before: datetime
    available: float
    expiry: str
    strike: float
    side: str
    symbol: str
    token: str


QuoteFn = "Callable[[str, datetime], ChainRow | None]"


class SimBook:
    def __init__(self, cfg: StrategyConfig, timeframe: str, lot: int):
        self.cfg, self.tf, self.lot = cfg, timeframe, lot
        self.trades: list[SimTrade] = []
        self.open: dict[int, SimTrade] = {}
        self.pending: list[Pending] = []
        self.kill: dict | None = None             # {"reason", "day"}
        self.blocked: dict[str, int] = {}         # risk rule -> entries blocked
        self.rejected: dict[str, int] = {}        # fill rejections by reason
        self.signals = 0                          # confirmed decisions with entry permission
        self.events: list[dict] = []

    # ---- risk state (mirrors TraderService.risk_state) ---------------------------
    def risk_state(self, now: datetime, quote) -> RiskState:
        day = now.astimezone(IST).date()
        today = [t for t in self.trades if t.entry_ts.astimezone(IST).date() == day]
        realized = sum(t.realized for t in today)
        streak, last_loss = 0, None
        for t in sorted((t for t in today if t.closed), key=lambda t: t.exit_ts, reverse=True):
            if t.realized < 0:
                streak += 1
                last_loss = last_loss or t.exit_ts
            else:
                break
        opens = []
        for t in self.open.values():
            q = quote(t.token, now)
            bid = (q.bid or q.ltp) if q else None
            bid = bid or t.entry_price
            opens.append(OpenPos(str(t.id), t.symbol, t.direction, t.entry_price * t.pos.qty_open,
                                 (bid - t.entry_price) * t.pos.qty_open))
        return RiskState(now, realized, opens, streak, last_loss, self.kill is not None,
                         self.kill["reason"] if self.kill else None)

    # ---- decisions -----------------------------------------------------------
    def on_decision(self, d: dict, now: datetime, quote, data_blocked: bool) -> None:
        for t in list(self.open.values()):
            act = pm.on_decision(t.pos, d, self.cfg.risk)
            if act:
                self._exit(t, act.qty, act.reason, now, quote(t.token, now), act.detail)
        if not d.get("entry_permitted"):
            return
        self.signals += 1
        q0 = d["contract"]["quote"]
        st = self.risk_state(now, quote)
        st.data_blocked = data_blocked
        v = check_entry(d["direction"], q0["symbol"], st, self.cfg.risk)
        if not v.allowed:
            for rule, _ in v.failures:
                self.blocked[rule] = self.blocked.get(rule, 0) + 1
            return
        exp, strike, side = q0["token"].split(":")
        self.pending.append(Pending(d, now + timedelta(milliseconds=self.cfg.execution.latency_ms),
                                    v.available_capital, exp, float(strike), side, q0["symbol"], q0["token"]))

    def fill_pending(self, ts: datetime, quote) -> None:
        """Entries fill on the first chain snapshot after the simulated order latency."""
        r, ex = self.cfg.risk, self.cfg.execution
        keep = []
        for p in self.pending:
            if ts < p.not_before:
                keep.append(p)
                continue
            q = quote(p.token, ts)
            if q is None or not q.ask:
                self._reject("no ask quote")
                continue
            plan = plan_exits(q.ask, r, (p.decision.get("contract") or {}).get("quote", {}).get("delta"),
                              p.decision.get("nifty_atr"))
            size = size_position(q.ask, self.lot, p.available, r, ex, plan.stop_distance)
            if size.lots < 1:
                self.blocked["sizing"] = self.blocked.get("sizing", 0) + 1
                continue
            fill = simulate("BUY", size.qty, [Level(q.ask, q.ask_qty or 0)], 0.05, self.lot, ex)
            if fill.filled_qty == 0:
                self._reject(fill.reason or "rejected")
                continue
            pos = pm.open_position(str(len(self.trades) + 1), p.symbol, p.token, p.decision["direction"], self.lot,
                                   0.05, fill.avg_price, fill.filled_qty, ts, r, plan)
            t = SimTrade(len(self.trades) + 1, self.tf, p.symbol, p.token, p.decision["direction"], p.expiry,
                         p.strike, p.side, self.lot, pos, ts, fill.avg_price, fill.filled_qty, pos.stop,
                         {k: p.decision.get(k) for k in ("ts", "classification", "condition", "bullish_score",
                                                         "bearish_score", "contract_score")},
                         charges=fill.costs.total)
            t.decision["entry_fill"] = {"status": fill.status, "slippage": fill.slippage, "requested": size.qty,
                                        "limited_by": size.limited_by}
            self.trades.append(t)
            self.open[t.id] = t
        self.pending = keep

    def _reject(self, reason: str) -> None:
        self.rejected[reason] = self.rejected.get(reason, 0) + 1

    # ---- exits & management --------------------------------------------------
    def _exit(self, t: SimTrade, qty: int, reason: str, ts: datetime, q: ChainRow | None, detail: str = "") -> None:
        q = q or ChainRow(t.strike, t.side, None, None, None, None, None, None, None, None, None, None, None, None)
        bids = [Level(q.bid, q.bid_qty or qty)] if q.bid else []
        fill = simulate("SELL", min(qty, t.pos.qty_open), bids, 0.05, t.lot, self.cfg.execution, fallback_price=q.ltp)
        if fill.filled_qty == 0:
            # no price at all: hold the position, the next snapshot tries again
            self.events.append({"ts": ts, "trade": t.id, "event": "EXIT_REJECTED", "reason": fill.reason})
            return
        t.gross += (fill.avg_price - t.entry_price) * fill.filled_qty
        t.charges += fill.costs.total
        t.pos.qty_open -= fill.filled_qty
        t.exits.append({"ts": ts.isoformat(), "qty": fill.filled_qty, "price": fill.avg_price, "reason": reason,
                        "detail": detail, "fallback_ltp": not bids})
        if t.pos.qty_open == 0:
            t.exit_ts, t.exit_reason = ts, reason
            self.open.pop(t.id, None)

    def on_snapshot(self, ts: datetime, quote) -> None:
        """One chain snapshot: pending entries, then stops/targets/trailing/time/session, then daily limit."""
        self.fill_pending(ts, quote)
        for t in list(self.open.values()):
            if t.entry_ts == ts:
                continue
            q = quote(t.token, ts)
            bid = (q.bid or q.ltp) if q else None
            if not bid:
                continue
            for a in pm.on_quote(t.pos, bid, ts, self.cfg.risk):
                if a.kind == "EXIT" and t.id in self.open:
                    self._exit(t, a.qty, a.reason, ts, q, a.detail)
        st = self.risk_state(ts, quote)
        if self.kill is None and daily_limit_breached(st, self.cfg.risk):
            self.kill = {"reason": f"daily loss limit: {st.day_pnl:.0f} <= -{daily_loss_limit(self.cfg.risk):.0f}",
                         "day": ts.astimezone(IST).date()}
            self.events.append({"ts": ts, "event": "KILL_SWITCH", "reason": self.kill["reason"]})
            if self.cfg.risk.kill_switch_positions == "close_all":
                for t in list(self.open.values()):
                    self._exit(t, t.pos.qty_open, "kill_switch", ts, quote(t.token, ts), self.kill["reason"])

    def end_of_day(self, ts: datetime, quote) -> None:
        """Anything still open at the last snapshot of the session is squared off there."""
        self.pending.clear()
        for t in list(self.open.values()):
            self._exit(t, t.pos.qty_open, "session_end", ts, quote(t.token, ts), "end of session data")
        for t in list(self.open.values()):   # no price at all: close at entry, flagged
            t.exits.append({"ts": ts.isoformat(), "qty": t.pos.qty_open, "price": t.entry_price,
                            "reason": "no_data_close", "detail": "no quote; closed at entry price", "fallback_ltp": True})
            t.pos.qty_open, t.exit_ts, t.exit_reason = 0, ts, "no_data_close"
            self.open.pop(t.id)

    def new_day(self, day) -> None:
        if self.kill and self.kill["day"] < day:   # automatic kill switch clears next session (as live)
            self.kill = None
