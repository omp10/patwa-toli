"""The 14 reports of SOW 19. Each builder reads the database (and Redis for live state) and returns a Report."""
import json
from collections import Counter
from datetime import date, datetime, time, timedelta, timezone
from typing import Awaitable, Callable

from redis.asyncio import Redis
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.db.models import (Alert, BacktestRun, BacktestTrade, Candle, DataQualityEvent, Decision, PaperOrder,
                           PaperTrade, RiskEvent)
from app.marketdata.clock import IST
from app.marketdata.store import UNIVERSE_KEY
from app.performance.metrics import compute
from app.reports.model import Report, Table
from app.strategy.store import active_config

Sessions = async_sessionmaker[AsyncSession]
SYSTEM_ALERTS = ["system_error", "data_disconnected", "data_restored", "service_failure", "system_recovery",
                 "broker_api_failure", "data_delay", "websocket_disconnected", "database_failure"]


def _utc(x: datetime | None) -> datetime | None:
    return None if x is None else x if x.tzinfo else x.replace(tzinfo=timezone.utc)


def _ist(x: datetime | None) -> str:
    return _utc(x).astimezone(IST).strftime("%d-%b %H:%M") if x else ""


def _r(v, d=2):
    return None if v is None else round(v, d)


def bounds(d_from: date, d_to: date) -> tuple[datetime, datetime]:
    return (datetime.combine(d_from, time.min, tzinfo=IST).astimezone(timezone.utc),
            datetime.combine(d_to, time.max, tzinfo=IST).astimezone(timezone.utc))


def period(p: dict) -> tuple[date, date]:
    """Resolves the period from any of: date / week_of / month / from+to (IST dates)."""
    today = datetime.now(IST).date()
    if p.get("date"):
        d = date.fromisoformat(p["date"])
        return d, d
    if p.get("week_of"):
        d = date.fromisoformat(p["week_of"])
        mon = d - timedelta(days=d.weekday())
        return mon, mon + timedelta(days=6)
    if p.get("month"):
        y, m = map(int, p["month"].split("-"))
        nxt = date(y + (m == 12), m % 12 + 1, 1)
        return date(y, m, 1), nxt - timedelta(days=1)
    lo = date.fromisoformat(p["from"]) if p.get("from") else today - timedelta(days=30)
    hi = date.fromisoformat(p["to"]) if p.get("to") else today
    if lo > hi:
        raise ValueError("'from' is after 'to'")
    return lo, hi


def _filters(p: dict) -> dict:
    return {k: v for k, v in p.items() if v not in (None, "")}


# ---- shared loaders ---------------------------------------------------------------
async def _trades(sessions: Sessions, lo: datetime, hi: datetime, p: dict):
    q = select(PaperTrade, Decision).outerjoin(Decision, Decision.id == PaperTrade.decision_id) \
        .where(PaperTrade.status == "CLOSED", PaperTrade.entry_ts >= lo, PaperTrade.entry_ts <= hi) \
        .order_by(PaperTrade.entry_ts)
    if p.get("direction"):
        q = q.where(PaperTrade.direction == p["direction"])
    if p.get("strategy_version"):
        q = q.where(PaperTrade.strategy_version == p["strategy_version"])
    if p.get("timeframe"):
        q = q.where(Decision.timeframe == p["timeframe"])
    async with sessions() as s:
        return (await s.execute(q)).all()


def _perf_rows(pairs) -> list[dict]:
    out = []
    for t, d in pairs:
        out.append({"id": t.id, "entry_ts": _utc(t.entry_ts), "exit_ts": _utc(t.exit_ts) or _utc(t.entry_ts),
                    "realized_pnl": t.realized_pnl, "gross_pnl": t.gross_pnl, "charges": t.charges,
                    "direction": t.direction, "exit_reason": t.exit_reason, "expiry": t.expiry,
                    "strategy_version": t.strategy_version,
                    "classification": d.classification if d else None, "timeframe": d.timeframe if d else None,
                    "condition": d.condition if d else None,
                    "initial_risk": (t.entry_price - t.initial_stop) * t.initial_qty or None})
    return out


async def _decisions(sessions: Sessions, lo, hi, p: dict, *where):
    q = select(Decision).where(Decision.ts >= lo, Decision.ts <= hi, *where).order_by(Decision.ts)
    if p.get("timeframe"):
        q = q.where(Decision.timeframe == p["timeframe"])
    if p.get("strategy_version"):
        q = q.where(Decision.strategy_version == p["strategy_version"])
    async with sessions() as s:
        return (await s.execute(q)).scalars().all()


def _summary_from(perf: dict) -> list[tuple[str, object]]:
    s = perf["summary"] if "summary" in perf else perf
    return [("Signals", s.get("signals")), ("Paper trades", s["trades"]), ("Winning", s["wins"]),
            ("Losing", s["losses"]), ("Win rate %", s["win_rate"]), ("Net P&L", s["net_pnl"]),
            ("Gross P&L", s["gross_pnl"]), ("Charges", s["total_costs"]), ("Average profit", s["avg_profit"]),
            ("Average loss", s["avg_loss"]), ("Profit factor", s["profit_factor"]),
            ("Expectancy / trade", s["expectancy"]), ("Average R", s.get("avg_r")),
            ("Max drawdown", s["max_drawdown"]), ("Max consecutive wins", s["max_consecutive_wins"]),
            ("Max consecutive losses", s["max_consecutive_losses"]),
            ("Average holding (min)", s["avg_holding_minutes"]), ("Return on capital %", s["return_pct"])]


def _group_table(title: str, g: dict) -> Table:
    return Table(title, ["Group", "Trades", "Wins", "Win %", "Net P&L"],
                 [[k, v["trades"], v["wins"], v["win_rate"], v["net"]] for k, v in (g or {}).items()])


def _trade_table(pairs, title="Trades") -> Table:
    rows = []
    for t, d in pairs:
        dur = (_utc(t.exit_ts) - _utc(t.entry_ts)).total_seconds() / 60 if t.exit_ts else None
        rows.append([t.id[:8], _ist(t.entry_ts), t.symbol, t.direction, d.classification if d else "",
                     d.timeframe if d else "", t.initial_qty, _r(t.entry_price), _r(t.exit_price), _ist(t.exit_ts),
                     t.exit_reason or t.status, _r(dur, 0), _r(t.gross_pnl), _r(t.charges), _r(t.realized_pnl)])
    return Table(title, ["Trade", "Entry", "Contract", "Dir", "Setup", "TF", "Qty", "Entry price", "Exit price",
                         "Exit time", "Exit reason", "Held (min)", "Gross", "Charges", "Net"], rows)


GROUPS = (("by_direction", "CALL vs PUT"), ("by_classification", "By setup"), ("by_timeframe", "By timeframe"),
          ("by_condition", "By market condition"), ("by_expiry_type", "By expiry type"),
          ("by_exit_reason", "By exit type"), ("by_strategy_version", "By strategy version"),
          ("by_hour", "By entry hour (IST)"))


async def _performance(sessions: Sessions, key: str, title: str, p: dict, tables: list[str]) -> Report:
    d0, d1 = period(p)
    lo, hi = bounds(d0, d1)
    pairs = await _trades(sessions, lo, hi, p)
    decs = await _decisions(sessions, lo, hi, p, Decision.entry_permitted.is_(True))
    _, cfg = await active_config(sessions)
    perf = compute(_perf_rows(pairs), cfg.risk.capital, len(decs))
    rep = Report(key, title, f"{d0} to {d1}", _filters(p), _summary_from(perf))
    if "daily" in tables:
        rep.tables.append(Table("Daily P&L", ["Date", "Net P&L"], [[x["date"], x["pnl"]] for x in perf["daily"]]))
    for k, label in GROUPS:
        if k in tables or "all_groups" in tables:
            rep.tables.append(_group_table(label, perf[k]))
    rep.tables.append(_trade_table(pairs))
    return rep


# ---- the 14 reports ---------------------------------------------------------------
async def daily(sessions: Sessions, r: Redis | None, p: dict) -> Report:
    p = {**p, "date": p.get("date") or datetime.now(IST).date().isoformat()}
    rep = await _performance(sessions, "daily", "Daily Trading Report", p, ["by_direction", "by_exit_reason"])
    d0, d1 = period(p)
    lo, hi = bounds(d0, d1)
    decs = await _decisions(sessions, lo, hi, {})
    c = Counter(d.condition for d in decs)
    rep.summary[0:0] = [("Decisions", len(decs)),
                        ("Bullish / Bearish / Neutral / No trade",
                         f"{c['BULLISH']} / {c['BEARISH']} / {c['NEUTRAL']} / {c['NO_TRADE']}")]
    async with sessions() as s:
        risk_ev = (await s.execute(select(RiskEvent).where(RiskEvent.ts >= lo, RiskEvent.ts <= hi)
                                   .order_by(RiskEvent.ts))).scalars().all()
        alerts = (await s.execute(select(Alert).where(Alert.ts >= lo, Alert.ts <= hi, Alert.level != "info")
                                  .order_by(Alert.ts))).scalars().all()
    rep.tables.append(Table("Risk events", ["Time", "Rule", "Action", "Detail"],
                            [[_ist(e.ts), e.rule, e.action, e.detail] for e in risk_ev]))
    rep.tables.append(Table("Warnings and critical alerts", ["Time", "Level", "Type", "Message"],
                            [[_ist(a.ts), a.level, a.type, a.message] for a in alerts]))
    return rep


async def weekly(sessions, r, p):
    p = {**p, "week_of": p.get("week_of") or datetime.now(IST).date().isoformat()}
    return await _performance(sessions, "weekly", "Weekly Performance Report", p,
                              ["daily", "by_direction", "by_classification", "by_exit_reason"])


async def monthly(sessions, r, p):
    p = {**p, "month": p.get("month") or datetime.now(IST).strftime("%Y-%m")}
    return await _performance(sessions, "monthly", "Monthly Performance Report", p, ["daily", "all_groups"])


async def strategy(sessions, r, p):
    rep = await _performance(sessions, "strategy", "Strategy Performance Report", p, ["all_groups"])
    rep.notes.append("Filter by strategy version, timeframe or direction to compare configurations.")
    return rep


async def _signals(sessions, p: dict, key: str, title: str, *where) -> Report:
    d0, d1 = period(p)
    lo, hi = bounds(d0, d1)
    decs = await _decisions(sessions, lo, hi, p, *where)
    trades = {}
    if decs:
        async with sessions() as s:
            ids = [d.id for d in decs]
            for i in range(0, len(ids), 1000):
                for t in (await s.execute(select(PaperTrade).where(PaperTrade.decision_id.in_(ids[i:i + 1000])))
                          ).scalars():
                    trades[t.decision_id] = t
    rows, outcomes = [], []
    for d in decs:
        t = trades.get(d.id)
        if t and t.status == "CLOSED":
            outcomes.append(t.realized_pnl)
        rows.append([_ist(d.ts), d.timeframe, d.condition, d.classification, _r(d.bullish_score, 1),
                     _r(d.bearish_score, 1), _r(d.score_difference, 1), d.contract_symbol or "",
                     _r(d.contract_score, 0), "yes" if d.entry_permitted else "no", d.no_trade_reason or "",
                     (t.exit_reason if t.status == "CLOSED" else t.status) if t else "",
                     _r(t.realized_pnl) if t else None])
    wins = sum(1 for x in outcomes if x > 0)
    rep = Report(key, title, f"{d0} to {d1}", _filters(p),
                 [("Signals", len(decs)), ("Entry permitted", sum(bool(d.entry_permitted) for d in decs)),
                  ("Traded", len(trades)), ("Closed trades", len(outcomes)),
                  ("Win rate % (closed)", round(wins / len(outcomes) * 100, 1) if outcomes else None),
                  ("Net P&L (closed)", round(sum(outcomes), 2)),
                  ("Average score gap", round(sum(d.score_difference for d in decs) / len(decs), 1) if decs else None)])
    rep.tables.append(Table("Signals", ["Time", "TF", "Condition", "Class", "Bull", "Bear", "Gap", "Contract",
                                        "Contract score", "Entry", "No-trade reason", "Outcome", "Net P&L"], rows))
    return rep


async def bullish(sessions, r, p):
    return await _signals(sessions, p, "bullish", "Bullish Signal Report", Decision.condition == "BULLISH")


async def bearish(sessions, r, p):
    return await _signals(sessions, p, "bearish", "Bearish Signal Report", Decision.condition == "BEARISH")


async def a_plus(sessions, r, p):
    rep = await _signals(sessions, p, "a_plus", "A+ Setup Report", Decision.classification == "A_PLUS",
                         Decision.condition.in_(["BULLISH", "BEARISH"]))
    rep.notes.append("A+ means the leading score reached the A+ threshold with the required gap over the other side.")
    return rep


async def no_trade(sessions, r, p):
    d0, d1 = period(p)
    lo, hi = bounds(d0, d1)
    decs = await _decisions(sessions, lo, hi, p, Decision.entry_permitted.is_(False))
    reasons, missing, flags = Counter(), Counter(), Counter()
    for d in decs:
        reasons[d.no_trade_reason or d.condition] += 1
        for m in (d.detail or {}).get("required_confirmations", []):
            missing[m.split(":")[0]] += 1
        for f in (d.detail or {}).get("flags", []):
            if f.startswith("NO_TRADE"):
                flags[f.split(":", 1)[-1].strip().split(" ")[0]] += 1
    rep = Report("no_trade", "NO TRADE Analysis Report", f"{d0} to {d1}", _filters(p),
                 [("Decisions without entry", len(decs)),
                  ("Of which NEUTRAL", sum(d.condition == "NEUTRAL" for d in decs)),
                  ("Of which NO_TRADE", sum(d.condition == "NO_TRADE" for d in decs)),
                  ("Directional but blocked", sum(d.condition in ("BULLISH", "BEARISH") for d in decs))])
    rep.tables.append(Table("Why no trade", ["Reason", "Count"], [[k, v] for k, v in reasons.most_common(30)]))
    rep.tables.append(Table("Missing confirmations", ["Confirmation", "Count"],
                            [[k, v] for k, v in missing.most_common()]))
    rep.tables.append(Table("Market-condition blocks", ["Flag", "Count"], [[k, v] for k, v in flags.most_common()]))
    rep.tables.append(Table("Decisions", ["Time", "TF", "Condition", "Class", "Bull", "Bear", "Reason"],
                            [[_ist(d.ts), d.timeframe, d.condition, d.classification, _r(d.bullish_score, 1),
                              _r(d.bearish_score, 1),
                              d.no_trade_reason or "; ".join((d.detail or {}).get("reasons", [])[:2])]
                             for d in decs[-500:]], "latest 500"))
    return rep


async def positions(sessions, r, p):
    d0, d1 = period(p)
    lo, hi = bounds(d0, d1)
    async with sessions() as s:
        q = select(PaperTrade).where(PaperTrade.status == "OPEN")
        if p.get("direction"):
            q = q.where(PaperTrade.direction == p["direction"])
        open_ = (await s.execute(q)).scalars().all()
    closed = await _trades(sessions, lo, hi, p)
    state = json.loads(await r.get("trader:state") or "{}") if r is not None else {}
    live = {x.get("trade_id"): x for x in state.get("open_positions", [])}
    rep = Report("positions", "Open and Closed Position Report", f"{d0} to {d1}", _filters(p),
                 [("Open positions", len(open_)), ("Closed trades", len(closed)),
                  ("Unrealized P&L", state.get("unrealized")),
                  ("Realized P&L (closed, period)", round(sum(t.realized_pnl for t, _ in closed), 2))])
    rows = []
    for t in open_:
        lv = live.get(t.id) or {}
        rows.append([t.id[:8], _ist(t.entry_ts), t.symbol, t.qty_open, _r(t.entry_price), lv.get("bid"),
                     _r(lv.get("stop", t.stop_loss)), _r(t.target1), _r(t.target2),
                     "yes" if lv.get("trailing_active") else "no", lv.get("unrealized")])
    rep.tables.append(Table("Open positions", ["Trade", "Entry", "Contract", "Qty open", "Entry price", "Bid", "Stop",
                                               "Target 1", "Target 2", "Trailing", "Unrealized"], rows))
    rep.tables.append(_trade_table(closed, "Closed trades"))
    return rep


async def risk(sessions, r, p):
    d0, d1 = period(p)
    lo, hi = bounds(d0, d1)
    _, cfg = await active_config(sessions)
    async with sessions() as s:
        ev = (await s.execute(select(RiskEvent).where(RiskEvent.ts >= lo, RiskEvent.ts <= hi)
                              .order_by(RiskEvent.ts))).scalars().all()
        rejected = (await s.execute(select(PaperOrder).where(PaperOrder.ts >= lo, PaperOrder.ts <= hi,
                                                             PaperOrder.status == "REJECTED")
                                    .order_by(PaperOrder.ts))).scalars().all()
    perf = compute(_perf_rows(await _trades(sessions, lo, hi, p)), cfg.risk.capital)
    rk = cfg.risk
    limit = rk.capital * rk.daily_loss_limit_pct / 100
    rep = Report("risk", "Risk Management Report", f"{d0} to {d1}", _filters(p),
                 [("Capital", rk.capital), ("Risk per trade %", rk.risk_per_trade_pct),
                  ("Daily loss limit", round(limit, 2)), ("Max open positions", rk.max_positions),
                  ("Kill switch activations", sum("KILL" in e.action and "OFF" not in e.action for e in ev)),
                  ("Entries blocked", sum(e.action == "BLOCKED_ENTRY" for e in ev)), ("Orders rejected", len(rejected)),
                  ("Max drawdown", perf["summary"]["max_drawdown"]),
                  ("Max consecutive losses", perf["summary"]["max_consecutive_losses"]),
                  ("Worst day", perf["summary"]["worst_day"])])
    rep.tables.append(Table("Events by rule", ["Rule", "Action", "Count"],
                            [[k[0], k[1], v] for k, v in Counter((e.rule, e.action) for e in ev).most_common()]))
    rep.tables.append(Table("Daily P&L against the loss limit", ["Date", "Net P&L", "% of limit used"],
                            [[x["date"], x["pnl"], round(-x["pnl"] / limit * 100, 1) if x["pnl"] < 0 and limit else 0]
                             for x in perf["daily"]]))
    rep.tables.append(_group_table("Exit types", perf["by_exit_reason"]))
    rep.tables.append(Table("Risk events", ["Time", "Rule", "Action", "Detail", "User"],
                            [[_ist(e.ts), e.rule, e.action, e.detail, e.user_id or ""] for e in ev]))
    rep.tables.append(Table("Rejected orders", ["Time", "Contract", "Side", "Qty", "Reason"],
                            [[_ist(o.ts), o.symbol, o.side, o.requested_qty, o.reject_reason] for o in rejected]))
    return rep


async def _backtest_run(sessions, p) -> BacktestRun | None:
    async with sessions() as s:
        if p.get("run_id"):
            return await s.get(BacktestRun, p["run_id"])
        return (await s.execute(select(BacktestRun).where(BacktestRun.status == "done")
                                .order_by(BacktestRun.created_at.desc()).limit(1))).scalar_one_or_none()


async def timeframes(sessions, r, p):
    d0, d1 = period(p)
    lo, hi = bounds(d0, d1)
    _, cfg = await active_config(sessions)
    perf = compute(_perf_rows(await _trades(sessions, lo, hi, p)), cfg.risk.capital)
    rep = Report("timeframes", "Timeframe Comparison Report", f"{d0} to {d1}", _filters(p))
    rep.tables.append(_group_table("Live paper trading by timeframe", perf["by_timeframe"]))
    run = await _backtest_run(sessions, p)
    if run and run.results:
        res = run.results
        rep.summary += [("Backtest", run.name), ("Backtest range", f"{run.params.get('from')} to {run.params.get('to')}"),
                        ("Primary timeframe", res.get("primary_timeframe"))]
        rep.tables.append(Table("Backtest by timeframe", ["TF", "Signals", "Trades", "Win %", "Net P&L", "Costs",
                                                          "Profit factor", "Expectancy", "Avg R", "Max DD"],
                                [[c.get("timeframe"), c.get("signals"), c.get("trades"), c.get("win_rate"),
                                  c.get("net_pnl"), c.get("total_costs"), c.get("profit_factor"), c.get("expectancy"),
                                  c.get("avg_r"), c.get("max_drawdown")] for c in res.get("comparison", [])]))
        rep.notes += res.get("warnings", [])
    else:
        rep.notes.append("No finished backtest yet; run one on the Backtesting page to compare 3/5/10-minute profiles.")
    rep.notes.append("A faster timeframe is not assumed to be better (SOW 7).")
    return rep


async def contracts(sessions, r, p):
    d0, d1 = period(p)
    lo, hi = bounds(d0, d1)
    decs = await _decisions(sessions, lo, hi, p, Decision.condition.in_(["BULLISH", "BEARISH"]))
    rows, fails, money = [], Counter(), Counter()
    for d in decs:
        c = (d.detail or {}).get("contract") or {}
        q = c.get("quote") or {}
        for f in c.get("failed", []):
            fails[f] += 1
        if c:
            money[c.get("moneyness")] += 1
        spread = _r(q["ask"] - q["bid"]) if q.get("ask") and q.get("bid") else None
        rows.append([_ist(d.ts), d.condition, q.get("symbol", ""), c.get("moneyness", ""), q.get("strike"),
                     _r(c.get("premium")), _r(q.get("delta"), 3), _r(q.get("iv"), 1), spread,
                     q.get("volume"), q.get("oi"), _r(c.get("suitability"), 0),
                     ("pass" if c.get("passed") else "fail") if c else "none", ", ".join(c.get("failed", []))])
    scores = [x[11] for x in rows if x[11] is not None]
    rep = Report("contracts", "Contract Selection Report", f"{d0} to {d1}", _filters(p),
                 [("Directional decisions", len(decs)), ("With a contract", len(scores)),
                  ("Average suitability", round(sum(scores) / len(scores), 1) if scores else None),
                  ("Passed all mandatory checks", sum(1 for x in rows if x[12] == "pass"))])
    rep.tables.append(Table("Moneyness chosen", ["Moneyness", "Count"], [[k, v] for k, v in money.most_common()]))
    rep.tables.append(Table("Failed checks", ["Check", "Count"], [[k, v] for k, v in fails.most_common()]))
    rep.tables.append(Table("Selections", ["Time", "Condition", "Contract", "Moneyness", "Strike", "Premium", "Delta",
                                           "IV %", "Spread", "Volume", "OI", "Suitability", "Checks", "Failed"], rows))
    return rep


async def backtest(sessions, r, p):
    run = await _backtest_run(sessions, p)
    if not run or not run.results:
        return Report("backtest", "Backtesting Report", "-", _filters(p), notes=["No finished backtest found."])
    res = run.results
    tf = p.get("timeframe") or res.get("primary_timeframe")
    tfs = res.get("timeframes", {})
    if tf not in tfs and tfs:
        tf = next(iter(tfs))
    t = tfs.get(tf, {})
    rep = Report("backtest", "Backtesting Report", f"{run.params.get('from')} to {run.params.get('to')}",
                 {"run": run.name, "timeframe": tf, "strategy_version": (run.config or {}).get("version")},
                 [("Data sources", ", ".join(res.get("data_sources", [])))]
                 + (_summary_from(t) if t.get("trades") is not None or "summary" in t else []))
    rep.notes += res.get("warnings", [])
    if run.params.get("override_changes"):
        rep.tables.append(Table("Settings changed for this run", ["Setting", "Base", "Used"],
                                [[c["path"], json.dumps(c["old"]), json.dumps(c["new"])]
                                 for c in run.params["override_changes"]]))
    rep.tables.append(Table("Timeframe comparison", ["TF", "Signals", "Trades", "Win %", "Net P&L", "Profit factor",
                                                     "Expectancy", "Avg R", "Max DD"],
                            [[c.get("timeframe"), c.get("signals"), c.get("trades"), c.get("win_rate"),
                              c.get("net_pnl"), c.get("profit_factor"), c.get("expectancy"), c.get("avg_r"),
                              c.get("max_drawdown")] for c in res.get("comparison", [])]))
    v = (res.get("validation") or {}).get("by_timeframe", {}).get(tf, {})
    keys = ("trades", "win_rate", "net_pnl", "profit_factor")
    rows = [["In-sample", *[(v.get("in_sample") or {}).get(k) for k in keys]],
            ["Out-of-sample", *[(v.get("out_of_sample") or {}).get(k) for k in keys]]]
    rows += [[f"{w.get('from')} to {w.get('to')}", *[w.get(k) for k in keys]] for w in v.get("walk_forward", [])]
    rep.tables.append(Table("Validation", ["Period", "Trades", "Win %", "Net P&L", "Profit factor"], rows))
    for k, label in (("by_market_condition", "By market condition"), ("by_classification", "By setup"),
                     ("by_expiry_type", "By expiry"), ("by_exit_reason", "By exit type")):
        rep.tables.append(_group_table(label, t.get(k, {})))
    async with sessions() as s:
        trades = (await s.execute(select(BacktestTrade).where(BacktestTrade.run_id == run.id,
                                                              BacktestTrade.timeframe == tf)
                                  .order_by(BacktestTrade.entry_ts))).scalars().all()
    rep.tables.append(Table("Trades", ["Entry", "Contract", "Dir", "Qty", "Entry price", "Exit", "Exit price",
                                       "Reason", "Setup", "Session", "Charges", "Net"],
                            [[_ist(x.entry_ts), x.symbol, x.direction, x.qty, _r(x.entry_price), _ist(x.exit_ts),
                              _r(x.exit_price), x.exit_reason, x.classification, ", ".join(x.market_conditions or []),
                              _r(x.charges), _r(x.realized_pnl)] for x in trades]))
    return rep


HEARTBEATS = (("Market data", "md:health", "heartbeat_at"), ("Analysis", "analysis:latest", "ts"),
              ("Decision", "decision:latest", "ts"), ("Trader", "trader:state", "ts"))


async def heartbeats(r: Redis) -> list[tuple[str, str | None, float | None]]:
    """(service, last update ISO, seconds ago) from the state each worker writes to Redis."""
    now = datetime.now(timezone.utc)
    out = []
    for name, key, fld in HEARTBEATS:
        raw = await r.get(key)
        ts = (json.loads(raw) or {}).get(fld) if raw else None
        age = None
        if ts:
            try:
                age = (now - _utc(datetime.fromisoformat(str(ts)))).total_seconds()
            except ValueError:
                pass
        out.append((name, ts, age))
    return out


async def health(sessions, r, p):
    p = {**p, "from": p.get("from") or (datetime.now(IST).date() - timedelta(days=7)).isoformat()}
    d0, d1 = period(p)
    lo, hi = bounds(d0, d1)
    async with sessions() as s:
        dq = (await s.execute(select(DataQualityEvent).where(DataQualityEvent.ts >= lo, DataQualityEvent.ts <= hi))
              ).scalars().all()
        al = (await s.execute(select(Alert).where(Alert.ts >= lo, Alert.ts <= hi, Alert.type.in_(SYSTEM_ALERTS))
                              .order_by(Alert.ts.desc()).limit(500))).scalars().all()
    live, h = [], {}
    if r is not None:
        live = [[n, ts or "never", _r(age, 0)] for n, ts, age in await heartbeats(r)]
        h = json.loads(await r.get("md:health") or "{}")
    rep = Report("health", "System Health Report", f"{d0} to {d1}", _filters(p),
                 [("Broker", h.get("broker")), ("Market open", h.get("market_open")),
                  ("New entries blocked by data", h.get("entries_blocked")),
                  ("Data-quality events", len(dq)), ("Critical data events", sum(e.severity == "critical" for e in dq)),
                  ("System alerts", len(al))])
    rep.tables.append(Table("Services (now)", ["Service", "Last update", "Seconds ago"], live))
    bc = json.loads(await r.get("validation:broker:last") or "null") if r is not None else None
    if bc:
        rep.summary.append(("Last broker check", f"{bc['verdict'].upper()} ({bc['broker']}, {bc['ts'][:16]})"))
        rep.tables.append(Table("Last broker check", ["Check", "Status", "Detail"],
                                [[c["name"], c["status"], c["detail"]] for c in bc["checks"]]))
    else:
        rep.notes.append("No broker check has been run yet: python -m app.validation.broker_check")
    rep.tables.append(Table("Data-quality events by kind", ["Kind", "Severity", "Count"],
                            [[k, sv, n] for (k, sv), n in Counter((e.kind, e.severity) for e in dq).most_common()]))
    rep.tables.append(Table("System alerts", ["Time", "Level", "Type", "Message"],
                            [[_ist(a.ts), a.level, a.type, a.message] for a in al], "latest 500"))
    return rep


HORIZONS = (5, 15, 30)


def follow_through(decs, closes: dict[datetime, float]) -> list[dict]:
    """NIFTY move in the signalled direction h minutes after each decision. The base is the last 1m close
    known when the decision was made (the bar that closed before it), so nothing is measured early."""
    out = []
    for d in decs:
        t = _utc(d.ts).replace(second=0, microsecond=0)
        base_ts = next((t - timedelta(minutes=k) for k in range(1, 4) if t - timedelta(minutes=k) in closes), None)
        sign = 1 if d.condition == "BULLISH" else -1
        row = {"d": d, "moves": {}}
        if base_ts is not None:
            for h in HORIZONS:
                c = closes.get(base_ts + timedelta(minutes=h))
                if c is not None:
                    row["moves"][h] = (c - closes[base_ts]) * sign
        out.append(row)
    return out


def _ft_stats(rows) -> list:
    out = []
    for h in HORIZONS:
        m = [r["moves"][h] for r in rows if h in r["moves"]]
        out += [round(sum(x > 0 for x in m) / len(m) * 100, 1) if m else None,
                round(sum(m) / len(m), 1) if m else None]
    return out


async def signal_quality(sessions, r, p):
    d0, d1 = period(p)
    lo, hi = bounds(d0, d1)
    decs = await _decisions(sessions, lo, hi, p, Decision.condition.in_(["BULLISH", "BEARISH"]))
    u = json.loads(await r.get(UNIVERSE_KEY) or "{}") if r is not None else {}
    sym = (u.get("index") or {}).get("symbol")
    closes: dict[datetime, float] = {}
    if sym and decs:
        async with sessions() as s:
            for ts, c in (await s.execute(select(Candle.ts, Candle.close).where(
                    Candle.symbol == sym, Candle.timeframe == "1m", Candle.ts >= lo - timedelta(minutes=5),
                    Candle.ts <= hi + timedelta(minutes=max(HORIZONS) + 1)))).all():
                closes[_utc(ts)] = c
    rows = follow_through(decs, closes)
    head = ["Group", "Signals"] + [x for h in HORIZONS for x in (f"Right way {h}m %", f"Avg pts {h}m")]
    groups: dict[str, list] = {}
    for x in rows:
        d = x["d"]
        for g in ("All directional", f"{d.classification} {d.condition.lower()}",
                  "Entry permitted" if d.entry_permitted else "Not permitted"):
            groups.setdefault(g, []).append(x)
    rep = Report("signal_quality", "Signal Follow-through Report", f"{d0} to {d1}", _filters(p))
    rep.tables.append(Table("Did NIFTY move the signalled way?", head,
                            [[g, len(v), *_ft_stats(v)] for g, v in groups.items()]))
    async with sessions() as s:
        trades = (await s.execute(select(PaperTrade).where(PaperTrade.entry_ts >= lo, PaperTrade.entry_ts <= hi))
                  ).scalars().all()
        orders = (await s.execute(select(PaperOrder).where(PaperOrder.ts >= lo, PaperOrder.ts <= hi))).scalars().all()
    slip = [t.entry_price - t.signal_price for t in trades if t.signal_price]
    filled = [o for o in orders if o.status in ("FILLED", "PARTIAL")]
    all_ft = _ft_stats(rows)
    rep.summary = [("Directional signals", len(decs)), ("Measured (NIFTY data available)", sum(bool(x["moves"]) for x in rows)),
                   *[(f"Right way after {h}m %", all_ft[2 * i]) for i, h in enumerate(HORIZONS)],
                   ("Paper entries", len(trades)),
                   ("Avg entry vs signal ask (Rs)", round(sum(slip) / len(slip), 2) if slip else None),
                   ("Avg slippage per fill (Rs)", round(sum(o.slippage for o in filled) / len(filled), 2) if filled else None),
                   ("Partial fills", sum(o.status == "PARTIAL" for o in orders)),
                   ("Rejected orders", sum(o.status == "REJECTED" for o in orders))]
    rep.tables.append(Table("Signals", ["Time", "TF", "Condition", "Class", "Entry", *[f"{h}m pts" for h in HORIZONS]],
                            [[_ist(x["d"].ts), x["d"].timeframe, x["d"].condition, x["d"].classification,
                              "yes" if x["d"].entry_permitted else "no",
                              *[_r(x["moves"].get(h), 1) for h in HORIZONS]] for x in rows[-500:]], "latest 500"))
    if not sym:
        rep.notes.append("NIFTY symbol unknown: start the market-data worker once.")
    rep.notes.append("'Right way' only says the index moved in the signal's direction; it ignores option costs, "
                     "spread and decay. Compare it across setups and weeks, not as a profit forecast.")
    return rep


Builder = Callable[[Sessions, Redis | None, dict], Awaitable[Report]]
# key -> (title, period kind, extra filters, builder). Period kinds: date, week_of, month, range, none.
REPORTS: dict[str, tuple[str, str, list[str], Builder]] = {
    "daily": ("Daily Trading Report", "date", [], daily),
    "weekly": ("Weekly Performance Report", "week_of", ["direction", "timeframe"], weekly),
    "monthly": ("Monthly Performance Report", "month", ["direction", "timeframe"], monthly),
    "strategy": ("Strategy Performance Report", "range", ["strategy_version", "timeframe", "direction"], strategy),
    "bullish": ("Bullish Signal Report", "range", ["timeframe", "strategy_version"], bullish),
    "bearish": ("Bearish Signal Report", "range", ["timeframe", "strategy_version"], bearish),
    "a_plus": ("A+ Setup Report", "range", ["timeframe", "strategy_version"], a_plus),
    "no_trade": ("NO TRADE Analysis Report", "range", ["timeframe", "strategy_version"], no_trade),
    "positions": ("Open and Closed Position Report", "range", ["direction"], positions),
    "risk": ("Risk Management Report", "range", [], risk),
    "timeframes": ("Timeframe Comparison Report", "range", ["run_id"], timeframes),
    "contracts": ("Contract Selection Report", "range", ["timeframe"], contracts),
    "backtest": ("Backtesting Report", "none", ["run_id", "timeframe"], backtest),
    "health": ("System Health Report", "range", [], health),
    "signal_quality": ("Signal Follow-through Report", "range", ["timeframe", "strategy_version"], signal_quality),
}


async def build(key: str, sessions: Sessions, r: Redis | None, params: dict) -> Report:
    if key not in REPORTS:
        raise KeyError(key)
    return await REPORTS[key][3](sessions, r, _filters(params))
