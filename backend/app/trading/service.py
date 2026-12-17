"""Paper Trading Execution Engine (SOW 3.5, 3.6, 9, 10).

Listens for confirmed decisions, applies the independent risk checks, sizes the position,
simulates the order against the live order book, then manages the position (stop, targets,
trailing, time/session/technical exits) until it is closed. No order ever reaches a broker.
"""
import asyncio
import json
import logging
from datetime import datetime, timedelta, timezone

from redis.asyncio import Redis
from redis.exceptions import RedisError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.alerts.service import Alerts
from app.analysis.service import DECISION_GROUP, DECISION_STREAM, ensure_decision_group
from app.db.models import AuditLog, PaperOrder, PaperTrade, RiskEvent, TradeEvent
from app.marketdata.clock import IST
from app.monitoring.latency import ms_since, record
from app.marketdata.store import HEALTH_KEY, PINNED_KEY, TICK_KEY, UNIVERSE_KEY
from app.strategy.config import StrategyConfig
from app.strategy.store import CHANNEL as CONFIG_CHANNEL, active_config
from app.trading import position as pm
from app.trading.fills import Fill, Level, simulate
from app.trading.risk import OpenPos, RiskState, available_capital, check_entry, daily_limit_breached, \
    daily_loss_limit
from app.trading.exits import plan_exits
from app.trading.sizing import size_position

log = logging.getLogger(__name__)
STATE_KEY = "trader:state"
# risk rule -> the specific SOW 20 alert sent alongside the generic entry_blocked
BLOCK_ALERTS = {"max_positions": "max_positions", "duplicate_contract": "duplicate_blocked",
                "duplicate_direction": "duplicate_blocked", "capital": "insufficient_capital"}
KILL_KEY = "risk:kill_switch"            # {"active", "reason", "by", "ts", "auto"}
COMMANDS_KEY = "trader:commands"         # list of {"cmd": "close", "trade_id", "user_id"}
DECISION_CONSUMER = "trader-1"           # fixed, so a restarted trader re-reads its own unacknowledged entries


async def record_kill_switch(r: Redis, sessions: async_sessionmaker[AsyncSession], active: bool, reason: str,
                             by: str | None = None, auto: bool = False) -> bool:
    """Set/clear the kill switch; records reason, risk event, audit log and alert. False if unchanged.
    Used by both the trader (automatic, daily loss limit) and the API (manual)."""
    raw = await r.get(KILL_KEY)
    if bool(raw and json.loads(raw).get("active")) == active:
        return False
    now = datetime.now(timezone.utc)
    await r.set(KILL_KEY, json.dumps({"active": active, "reason": reason, "by": by, "auto": auto,
                                      "ts": now.isoformat()}))
    async with sessions() as s:
        s.add(RiskEvent(ts=now, rule="kill_switch", action="KILL_SWITCH_ON" if active else "KILL_SWITCH_OFF",
                        detail=reason[:500], user_id=by))
        s.add(AuditLog(user_id=by, action="kill_switch_on" if active else "kill_switch_off",
                       detail={"reason": reason, "auto": auto}))
        await s.commit()
    await Alerts(r, sessions).emit("kill_switch", f"Kill switch {'ACTIVATED' if active else 'released'}: {reason}",
                                   level="critical" if active else "info", active=active, auto=auto, by=by)
    return True


def _utc(ts: datetime) -> datetime:
    return ts if ts.tzinfo else ts.replace(tzinfo=timezone.utc)


def _stream_entries(resp) -> list:
    """XREADGROUP reply as [(id, fields)]: RESP2 gives [[stream, entries]], RESP3 {stream: entries}
    (some redis-py versions wrap entries in one more list)."""
    if not resp:
        return []
    out = []
    for es in (resp.values() if isinstance(resp, dict) else (r[1] for r in resp)):
        if len(es) == 1 and isinstance(es[0], list) and (not es[0] or isinstance(es[0][0], (list, tuple))):
            es = es[0]
        out.extend(es)
    return out


class TraderService:
    def __init__(self, redis: Redis, sessions: async_sessionmaker[AsyncSession], cfg: StrategyConfig,
                 latency: bool = True, clock=None):
        self.r, self.sessions, self.cfg = redis, sessions, cfg
        self.latency = latency
        self.clock = clock or (lambda: datetime.now(timezone.utc))
        self.alerts = Alerts(redis, sessions)
        self.positions: dict[str, pm.Position] = {}
        self.lock = asyncio.Lock()   # one state change at a time

    # ---- helpers -------------------------------------------------------------
    async def _json(self, key: str):
        raw = await self.r.get(key)
        return json.loads(raw) if raw else None

    async def alert(self, type_: str, message: str, **extra) -> None:
        await self.alerts.emit(type_, message, **extra)

    async def quote(self, token: str) -> dict | None:
        return await self._json(TICK_KEY.format(token))

    async def kill_switch(self) -> dict:
        return await self._json(KILL_KEY) or {"active": False}

    async def load_open(self) -> None:
        async with self.sessions() as s:
            rows = (await s.execute(select(PaperTrade).where(PaperTrade.status == "OPEN"))).scalars().all()
        for t in rows:
            st = dict(t.state)
            st["entry_ts"] = datetime.fromisoformat(st["entry_ts"])
            self.positions[t.id] = pm.Position(**st)
        await self._sync_pins()
        log.info("loaded %d open position(s)", len(self.positions))

    async def _sync_pins(self) -> None:
        pipe = self.r.pipeline()
        pipe.delete(PINNED_KEY)
        tokens = {p.token for p in self.positions.values()}
        if tokens:
            pipe.sadd(PINNED_KEY, *tokens)
        await pipe.execute()

    async def risk_state(self, now: datetime | None = None) -> RiskState:
        now = now or self.clock()
        day_start = datetime.combine(now.astimezone(IST).date(), datetime.min.time(), tzinfo=IST)             .astimezone(timezone.utc)
        async with self.sessions() as s:
            today = (await s.execute(select(PaperTrade).where(PaperTrade.entry_ts >= day_start))).scalars().all()
        realized = sum(t.realized_pnl for t in today)
        closed = sorted((t for t in today if t.status == "CLOSED" and t.exit_ts), key=lambda t: _utc(t.exit_ts),
                        reverse=True)
        streak, last_loss = 0, None
        for t in closed:
            if t.realized_pnl < 0:
                streak += 1
                last_loss = last_loss or _utc(t.exit_ts)
            else:
                break
        opens = []
        for p in self.positions.values():
            q = await self.quote(p.token)
            bid = (q or {}).get("bid") or (q or {}).get("ltp") or p.entry_price
            opens.append(OpenPos(p.trade_id, p.symbol, p.direction, p.entry_price * p.qty_open,
                                 (bid - p.entry_price) * p.qty_open))
        ks = await self.kill_switch()
        health = await self._json(HEALTH_KEY) or {}
        return RiskState(now, realized, opens, streak, last_loss, bool(ks.get("active")), ks.get("reason"),
                         bool(health.get("entries_blocked")))

    async def risk_event(self, rule: str, action: str, detail: str, decision_id: str | None = None,
                         user_id: str | None = None) -> None:
        async with self.sessions() as s:
            s.add(RiskEvent(ts=self.clock(), rule=rule, action=action, detail=detail[:500],
                            decision_id=decision_id, user_id=user_id))
            await s.commit()

    # ---- entries -------------------------------------------------------------
    async def on_decision(self, d: dict, decision_id: str | None = None,
                          queued_at: datetime | None = None) -> str | None:
        """Returns the new trade id, if any. queued_at is when the decision entered the stream."""
        async with self.lock:
            for p in list(self.positions.values()):
                act = pm.on_decision(p, d, self.cfg.risk)
                if act:
                    await self._exit(p, act.qty, act.reason, act.detail)
            if not d.get("entry_permitted"):
                return None
            if queued_at is not None:
                age = (self.clock() - queued_at).total_seconds()
                if age > self.cfg.risk.max_decision_age_s:
                    await self.risk_event("stale_decision", "BLOCKED_ENTRY",
                                          f"decision waited {age:.0f}s (limit {self.cfg.risk.max_decision_age_s}s)",
                                          decision_id)
                    await self.alert("entry_blocked", f"Entry blocked: decision {age:.0f}s old when the trader "
                                                      f"received it")
                    return None
            return await self._enter(d, decision_id)

    async def _enter(self, d: dict, decision_id: str | None) -> str | None:
        r, ex = self.cfg.risk, self.cfg.execution
        c = d["contract"]
        q0 = c["quote"]
        direction = d["direction"]
        st = await self.risk_state()
        verdict = check_entry(direction, q0["symbol"], st, r)
        if not verdict.allowed:
            for rule, detail in verdict.failures:
                await self.risk_event(rule, "BLOCKED_ENTRY", f"{direction} {q0['symbol']}: {detail}", decision_id)
            await self.alert("entry_blocked", f"Entry blocked: {', '.join(x[0] for x in verdict.failures)}",
                             symbol=q0["symbol"])
            for rule, detail in verdict.failures:
                if rule in BLOCK_ALERTS:
                    await self.alert(BLOCK_ALERTS[rule], f"{direction} {q0['symbol']} not entered: {detail}",
                                     symbol=q0["symbol"], rule=rule)
            return None

        if self.latency and ex.latency_ms:
            await asyncio.sleep(ex.latency_ms / 1000)   # the market moves while the order travels
        q = await self.quote(q0["token"])
        u = await self._json(UNIVERSE_KEY) or {}
        meta = next((o for o in u.get("options", []) if o["token"] == q0["token"]), {})
        tick = meta.get("tick_size") or 0.05
        lot = q0["lot_size"]
        now = self.clock()
        if not q or not (q.get("ask") or q.get("depth_asks")):
            await self._order(None, decision_id, now, q0["symbol"], "BUY", "entry", 0,
                              Fill("REJECTED", 0, 0, None, 0, None, "no live ask quote"), q, 0)
            await self.alert("order_rejected", f"Entry rejected: no live quote for {q0['symbol']}")
            return None
        asks = [Level(x["price"], x["qty"]) for x in q.get("depth_asks") or []] or [Level(q["ask"], q.get("ask_qty") or 0)]
        plan = plan_exits(asks[0].price, r, q0.get("delta"), d.get("nifty_atr"))
        size = size_position(asks[0].price, lot, verdict.available_capital, r, ex, plan.stop_distance)
        if size.lots < 1:
            fill = Fill("REJECTED", 0, 0, None, 0, None, f"position size 0 ({size.detail})")
            await self._order(None, decision_id, now, q0["symbol"], "BUY", "entry", 0, fill, q, ex.latency_ms)
            await self.risk_event("sizing", "BLOCKED_ENTRY", size.detail, decision_id)
            return None
        fill = simulate("BUY", size.qty, asks, tick, lot, ex)
        if fill.filled_qty == 0:
            await self._order(None, decision_id, now, q0["symbol"], "BUY", "entry", size.qty, fill, q, ex.latency_ms)
            await self.alert("order_rejected", f"Entry rejected: {fill.reason}", symbol=q0["symbol"])
            return None

        trade = PaperTrade(decision_id=decision_id, status="OPEN", symbol=q0["symbol"], token=q0["token"],
                           side=q0["side"], direction=direction, expiry=q0["expiry"], strike=q0["strike"],
                           lot_size=lot, initial_qty=fill.filled_qty, qty_open=fill.filled_qty,
                           signal_price=q0.get("ask"), entry_price=fill.avg_price, entry_ts=now,
                           initial_stop=0, stop_loss=0, target1=0, target2=0, charges=fill.costs.total,
                           realized_pnl=-fill.costs.total, gross_pnl=0, state={},
                           sizing={**size.__dict__}, strategy_version=self.cfg.version)
        async with self.sessions() as s:
            s.add(trade)
            await s.flush()
            p = pm.open_position(trade.id, q0["symbol"], q0["token"], direction, lot, tick, fill.avg_price,
                                 fill.filled_qty, now, r, plan)
            trade.initial_stop, trade.stop_loss, trade.target1, trade.target2 = p.stop, p.stop, p.target1, p.target2
            trade.state = p.to_dict()
            for ev, detail in (("SIGNAL", {"decision_id": decision_id, "classification": d["classification"],
                                           "scores": [d["bullish_score"], d["bearish_score"]]}),
                               ("RISK_APPROVED", {"available_capital": verdict.available_capital}),
                               ("SIZED", size.__dict__),
                               ("ENTRY_FILL", {"status": fill.status, "qty": fill.filled_qty, "price": fill.avg_price,
                                               "slippage": fill.slippage, "costs": fill.costs.to_dict()}),
                               ("STOPS_SET", {"stop": p.stop, "target1": p.target1, "target2": p.target2,
                                             "plan": plan.to_dict()})):
                s.add(TradeEvent(trade_id=trade.id, event=ev, detail=detail))
            s.add(self._order_row(trade.id, decision_id, now, q0["symbol"], "BUY", "entry", size.qty, fill, q,
                                  ex.latency_ms))
            await s.commit()
        self.positions[trade.id] = p
        await self._sync_pins()
        await self.alert("order_executed", f"Paper BUY {fill.filled_qty} {q0['symbol']} @ {fill.avg_price}"
                                  f"{' (partial)' if fill.status == 'PARTIAL' else ''}", trade_id=trade.id)
        log.info("ENTRY %s x%d @ %.2f stop %.2f T1 %.2f T2 %.2f", q0["symbol"], fill.filled_qty, fill.avg_price,
                 p.stop, p.target1, p.target2)
        if d.get("candle_close_at"):
            await record(self.r, "order", ms_since(datetime.fromisoformat(d["candle_close_at"]), self.clock()))
        return trade.id

    # ---- exits ---------------------------------------------------------------
    async def _exit(self, p: pm.Position, qty: int, reason: str, detail: str = "") -> int:
        ex = self.cfg.execution
        q = await self.quote(p.token) or {}
        bids = [Level(x["price"], x["qty"]) for x in q.get("depth_bids") or []]
        if not bids and q.get("bid"):
            bids = [Level(q["bid"], q.get("bid_qty") or qty)]
        qty = min(qty, p.qty_open)
        # in a market gap with no bids we still exit, at LTP minus slippage, and say so
        fill = simulate("SELL", qty, bids, p.tick, p.lot, ex, fallback_price=q.get("ltp"))
        now = self.clock()
        async with self.sessions() as s:
            t = await s.get(PaperTrade, p.trade_id)
            s.add(self._order_row(p.trade_id, None, now, p.symbol, "SELL", reason, qty, fill, q, 0))
            if fill.filled_qty == 0:
                s.add(TradeEvent(trade_id=p.trade_id, event="EXIT_REJECTED", detail={"reason": fill.reason}))
                await s.commit()
                return 0
            done_before = t.initial_qty - t.qty_open
            gross = (fill.avg_price - p.entry_price) * fill.filled_qty
            t.exit_price = round(((t.exit_price or 0) * done_before + fill.avg_price * fill.filled_qty)
                                 / (done_before + fill.filled_qty), 2)
            t.gross_pnl = round(t.gross_pnl + gross, 2)
            t.charges = round(t.charges + fill.costs.total, 2)
            t.realized_pnl = round(t.gross_pnl - t.charges, 2)
            p.qty_open -= fill.filled_qty
            t.qty_open = p.qty_open
            t.stop_loss = p.stop
            if p.qty_open == 0:
                t.status, t.exit_ts, t.exit_reason = "CLOSED", now, reason
            t.state = p.to_dict()
            s.add(TradeEvent(trade_id=p.trade_id, event="EXIT_FILL", detail={
                "reason": reason, "detail": detail, "status": fill.status, "qty": fill.filled_qty,
                "price": fill.avg_price, "slippage": fill.slippage, "costs": fill.costs.to_dict(),
                "gross": round(gross, 2), "fallback_ltp": not bids}))
            if p.qty_open == 0:
                s.add(TradeEvent(trade_id=p.trade_id, event="CLOSED",
                                 detail={"realized_pnl": t.realized_pnl, "reason": reason}))
            await s.commit()
            realized = t.realized_pnl
        if p.qty_open == 0:
            self.positions.pop(p.trade_id, None)
            await self._sync_pins()
        kind = "stop_loss_hit" if reason in ("stop_loss", "breakeven_stop", "trailing_stop") else \
            "target_hit" if reason.startswith("target") else \
            "position_closed" if p.qty_open == 0 else "order_executed"
        if p.qty_open == 0:
            await self.alert(kind, f"Closed {p.symbol} ({reason}) @ {fill.avg_price}: P&L {realized:+.2f}",
                             trade_id=p.trade_id)
            if realized < 0:
                await self._cooldown_alert()
        else:
            await self.alert(kind, f"Partial exit {fill.filled_qty} {p.symbol} ({reason}) @ {fill.avg_price}",
                             trade_id=p.trade_id)
        return fill.filled_qty

    async def _cooldown_alert(self) -> None:
        st, r = await self.risk_state(), self.cfg.risk
        if st.consecutive_losses == r.consecutive_loss_cooldown and st.last_loss_at:
            until = (st.last_loss_at + timedelta(minutes=r.cooldown_minutes)).astimezone(IST)
            await self.alert("loss_cooldown", f"{st.consecutive_losses} losses in a row: new entries paused until "
                                              f"{until:%H:%M}")

    async def manage(self, now: datetime | None = None) -> None:
        """Stops, targets, trailing, time and session exits for every open position."""
        now = now or self.clock()
        async with self.lock:
            for p in list(self.positions.values()):
                q = await self.quote(p.token)
                bid = (q or {}).get("bid") or (q or {}).get("ltp")
                if not bid:
                    continue
                before = p.stop
                for a in pm.on_quote(p, bid, now, self.cfg.risk):
                    if a.kind == "EXIT":
                        await self._exit(p, a.qty, a.reason, a.detail)
                    elif a.kind in ("MOVE_SL", "NOTE"):
                        if a.reason == "trailing_activated":
                            await self.alert("trailing_activated", f"Trailing stop active on {p.symbol}",
                                             trade_id=p.trade_id)
                        elif a.kind == "MOVE_SL" and p.trailing_active:
                            await self.alert("trailing_updated", f"Trailing stop on {p.symbol} moved "
                                             f"{before} -> {a.price}", trade_id=p.trade_id)
                        await self._event(p.trade_id, "SL_MOVED" if a.kind == "MOVE_SL" else a.reason.upper(),
                                          {"reason": a.reason, "from": before, "to": a.price, "detail": a.detail})
                if p.trade_id in self.positions:
                    await self._save_state(p)

    async def _event(self, trade_id: str, event: str, detail: dict) -> None:
        async with self.sessions() as s:
            s.add(TradeEvent(trade_id=trade_id, event=event, detail=detail))
            await s.commit()

    async def _save_state(self, p: pm.Position) -> None:
        async with self.sessions() as s:
            t = await s.get(PaperTrade, p.trade_id)
            if t and t.state != p.to_dict():
                t.state, t.stop_loss = p.to_dict(), p.stop
                await s.commit()

    # ---- kill switch & daily limit ---------------------------------------------
    async def set_kill_switch(self, active: bool, reason: str, by: str | None = None, auto: bool = False) -> None:
        if await record_kill_switch(self.r, self.sessions, active, reason, by, auto) and active:
            await self.kill_procedure(reason)

    async def kill_procedure(self, reason: str) -> None:
        """Safe position procedure (SOW 10.7): stopping new orders is separate from managing open ones."""
        if self.cfg.risk.kill_switch_positions != "close_all":
            return
        async with self.lock:
            for p in list(self.positions.values()):
                await self._exit(p, p.qty_open, "kill_switch", reason)

    async def check_limits(self) -> None:
        st = await self.risk_state()
        if daily_limit_breached(st, self.cfg.risk) and not st.kill_switch:
            await self.alert("daily_loss_limit", f"Daily loss limit reached: day P&L {st.day_pnl:.0f}")
            await self.set_kill_switch(True, f"daily loss limit: day P&L {st.day_pnl:.0f} <= "
                                             f"-{daily_loss_limit(self.cfg.risk):.0f}", auto=True)

    async def reset_daily_kill(self) -> None:
        """An automatic (daily-limit) kill switch clears at the start of a new trading day."""
        ks = await self.kill_switch()
        if ks.get("active") and ks.get("auto"):
            since = datetime.fromisoformat(ks["ts"]).astimezone(IST).date()
            if since < self.clock().astimezone(IST).date():
                await self.set_kill_switch(False, "new trading day", auto=True)

    async def commands(self) -> None:
        while raw := await self.r.rpop(COMMANDS_KEY):
            c = json.loads(raw)
            if c.get("cmd") == "kill_procedure":
                await self.kill_procedure(c.get("reason", "kill switch"))
            elif c.get("cmd") == "close" and c.get("trade_id") in self.positions:
                async with self.lock:
                    p = self.positions[c["trade_id"]]
                    await self._exit(p, p.qty_open, "manual", f"closed by user {c.get('user_id')}")

    async def publish_state(self) -> dict:
        r = self.cfg.risk
        st = await self.risk_state()
        opens = []
        for p in self.positions.values():
            q = await self.quote(p.token) or {}
            bid = q.get("bid") or q.get("ltp")
            opens.append({**p.to_dict(), "bid": bid, "ltp": q.get("ltp"), "quote_ts": q.get("ts"),
                          "unrealized": round((bid - p.entry_price) * p.qty_open, 2) if bid else None})
        until = None
        if st.consecutive_losses >= r.consecutive_loss_cooldown and st.last_loss_at:
            until = (st.last_loss_at + timedelta(minutes=r.cooldown_minutes)).isoformat()
        state = {"ts": self.clock().isoformat(), "capital": r.capital,
                 "realized_today": round(st.realized_today, 2), "unrealized": round(st.unrealized, 2),
                 "day_pnl": round(st.day_pnl, 2), "daily_loss_limit": daily_loss_limit(r),
                 "capital_in_use": round(st.capital_in_use, 2),
                 "available_capital": round(available_capital(st, r), 2),
                 "consecutive_losses": st.consecutive_losses, "cooldown_until": until,
                 "kill_switch": await self.kill_switch(), "data_blocked": st.data_blocked,
                 "open_positions": opens, "max_positions": r.max_positions}
        await self.r.set(STATE_KEY, json.dumps(state, default=str))
        return state

    # ---- order rows ----------------------------------------------------------
    @staticmethod
    def _order_row(trade_id, decision_id, ts, symbol, side, purpose, qty, fill: Fill, q, latency) -> PaperOrder:
        book = {k: (q or {}).get(k) for k in ("ltp", "bid", "ask", "bid_qty", "ask_qty", "ts")}
        return PaperOrder(trade_id=trade_id, decision_id=decision_id, ts=ts, symbol=symbol, side=side,
                          purpose=purpose, requested_qty=qty, filled_qty=fill.filled_qty, avg_price=fill.avg_price,
                          status=fill.status, reject_reason=fill.reason, slippage=fill.slippage,
                          costs=fill.costs.to_dict() if fill.costs else {}, quote=book, latency_ms=latency)

    async def _order(self, trade_id, decision_id, ts, symbol, side, purpose, qty, fill, q, latency) -> None:
        async with self.sessions() as s:
            s.add(self._order_row(trade_id, decision_id, ts, symbol, side, purpose, qty, fill, q, latency))
            await s.commit()

    # ---- decision stream -----------------------------------------------------
    async def read_decisions(self, pending: bool, block_ms: int | None = None) -> int:
        """Handle one batch. pending=True re-reads entries delivered earlier but never acknowledged
        (the trader died or lost its connection mid-batch). Returns how many entries were read."""
        resp = await self.r.xreadgroup(DECISION_GROUP, DECISION_CONSUMER, {DECISION_STREAM: "0" if pending else ">"},
                                       count=50, block=None if pending else block_ms)
        entries = _stream_entries(resp)
        for eid, fields in entries:
            await self._handle_decision(eid, fields)
        return len(entries)

    async def _handle_decision(self, eid, fields) -> None:
        eid = eid.decode() if isinstance(eid, bytes) else eid
        raw = (fields or {}).get("d", (fields or {}).get(b"d"))
        if raw is not None:   # None: trimmed from the stream while pending
            try:
                d = json.loads(raw)
                queued_at = datetime.fromtimestamp(int(eid.split("-")[0]) / 1000, timezone.utc)
                await self.on_decision(d, d.get("id"), queued_at)
            except Exception as e:  # noqa: BLE001
                log.exception("decision handling failed")
                await self.alerts.system_error("trader: decision handling", e)
        await self.r.xack(DECISION_STREAM, DECISION_GROUP, eid)

    # ---- loops ---------------------------------------------------------------
    async def _decisions(self) -> None:
        pending = True
        while True:
            try:
                if pending:
                    await ensure_decision_group(self.r)
                    pending = await self.read_decisions(pending=True) > 0
                else:
                    await self.read_decisions(pending=False, block_ms=5000)
            except RedisError as e:
                log.warning("decision stream read failed, retrying: %s", e)
                pending = True
                await asyncio.sleep(1)

    async def _loop(self) -> None:
        n = 0
        while True:
            try:
                await self.commands()
                await self.manage()
                if n % 2 == 0:
                    await self.check_limits()
                    await self.publish_state()
                if n % 60 == 0:
                    await self.reset_daily_kill()
            except Exception as e:  # noqa: BLE001
                log.exception("trader loop failed")
                await self.alerts.system_error("trader loop", e)
            n += 1
            await asyncio.sleep(1)

    async def _config_watch(self) -> None:
        pubsub = self.r.pubsub()
        await pubsub.subscribe(CONFIG_CHANNEL)
        async for m in pubsub.listen():
            if m.get("type") == "message":
                _, cfg = await active_config(self.sessions)
                async with self.lock:   # never swap rules in the middle of an order
                    self.cfg = cfg
                log.info("strategy config reloaded: %s", cfg.version)

    async def run(self) -> None:
        await self.load_open()
        await asyncio.gather(self._decisions(), self._loop(), self._config_watch())

