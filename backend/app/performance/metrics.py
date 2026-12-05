"""Performance analytics (SOW 11.8): pure functions over closed trades, shared with backtesting."""
from collections import defaultdict
from datetime import date, datetime, timedelta

from app.marketdata.clock import IST


def expiry_type(expiry: str | date) -> str:
    """NIFTY monthly contracts expire in the last week of the month: no other expiry follows in that month."""
    d = date.fromisoformat(expiry) if isinstance(expiry, str) else expiry
    return "monthly" if (d + timedelta(days=7)).month != d.month else "weekly"


def _group(trades: list[dict]) -> dict:
    pnl = [t["realized_pnl"] for t in trades]
    wins = [x for x in pnl if x > 0]
    return {"trades": len(trades), "wins": len(wins), "net": round(sum(pnl), 2),
            "win_rate": round(len(wins) / len(trades) * 100, 1) if trades else None}


def streaks(pnl: list[float]) -> tuple[int, int]:
    best_w = best_l = w = l = 0
    for x in pnl:
        w, l = (w + 1, 0) if x > 0 else (0, l + 1) if x < 0 else (0, 0)
        best_w, best_l = max(best_w, w), max(best_l, l)
    return best_w, best_l


def compute(trades: list[dict], capital: float, signals: int | None = None) -> dict:
    """trades: closed trades with entry_ts/exit_ts (datetime), realized_pnl, gross_pnl, charges, direction,
    exit_reason and optional classification/timeframe/condition/strategy_version/expiry."""
    ts = sorted(trades, key=lambda t: t["exit_ts"])
    pnl = [t["realized_pnl"] for t in ts]
    wins, losses = [x for x in pnl if x > 0], [x for x in pnl if x < 0]
    gross_win, gross_loss = sum(wins), -sum(losses)
    n = len(ts)

    equity, peak, max_dd, max_dd_pct, curve = capital, capital, 0.0, 0.0, []
    for t in ts:
        equity += t["realized_pnl"]
        peak = max(peak, equity)
        dd = peak - equity
        if dd > max_dd:
            max_dd, max_dd_pct = dd, dd / peak * 100
        curve.append({"ts": t["exit_ts"], "equity": round(equity, 2), "drawdown": round(-dd, 2),
                      "trade_id": t.get("id")})
    best_w, best_l = streaks(pnl)
    hold = [(t["exit_ts"] - t["entry_ts"]).total_seconds() / 60 for t in ts]
    rs = [t["realized_pnl"] / t["initial_risk"] for t in ts if t.get("initial_risk")]
    avg_win = gross_win / len(wins) if wins else 0.0
    avg_loss = -gross_loss / len(losses) if losses else 0.0
    win_rate = len(wins) / n if n else 0.0

    def by(key) -> dict:
        g = defaultdict(list)
        for t in ts:
            g[key(t) or "unknown"].append(t)
        return {k: _group(v) for k, v in sorted(g.items())}

    daily = defaultdict(float)
    for t in ts:
        daily[t["exit_ts"].astimezone(IST).date().isoformat()] += t["realized_pnl"]

    return {
        "summary": {
            "signals": signals, "trades": n, "wins": len(wins), "losses": len(losses),
            "breakeven": n - len(wins) - len(losses),
            "win_rate": round(win_rate * 100, 1) if n else None,
            "avg_profit": round(avg_win, 2), "avg_loss": round(avg_loss, 2),
            "net_pnl": round(sum(pnl), 2), "gross_pnl": round(sum(t["gross_pnl"] for t in ts), 2),
            "total_costs": round(sum(t["charges"] for t in ts), 2),
            "profit_factor": round(gross_win / gross_loss, 2) if gross_loss else None,
            "expectancy": round(sum(pnl) / n, 2) if n else None,     # average net P&L per trade
            "avg_r": round(sum(rs) / len(rs), 2) if rs else None,   # net P&L in multiples of initial risk
            "payoff_ratio": round(avg_win / -avg_loss, 2) if avg_loss else None,
            "max_drawdown": round(max_dd, 2), "max_drawdown_pct": round(max_dd_pct, 2),
            "max_consecutive_wins": best_w, "max_consecutive_losses": best_l,
            "avg_holding_minutes": round(sum(hold) / n, 1) if n else None,
            "best_trade": round(max(pnl), 2) if pnl else None, "worst_trade": round(min(pnl), 2) if pnl else None,
            "return_pct": round(sum(pnl) / capital * 100, 2) if capital else None,
            "best_day": round(max(daily.values()), 2) if daily else None,
            "worst_day": round(min(daily.values()), 2) if daily else None,
        },
        "equity_curve": curve,
        "daily": [{"date": d, "pnl": round(v, 2)} for d, v in sorted(daily.items())],
        "by_direction": by(lambda t: t["direction"]),
        "by_exit_reason": by(lambda t: t["exit_reason"]),
        "by_classification": by(lambda t: t.get("classification")),
        "by_timeframe": by(lambda t: t.get("timeframe")),
        "by_condition": by(lambda t: t.get("condition")),
        "by_expiry_type": by(lambda t: expiry_type(t["expiry"]) if t.get("expiry") else None),
        "by_strategy_version": by(lambda t: t.get("strategy_version")),
        "by_hour": by(lambda t: f"{t['entry_ts'].astimezone(IST).hour:02d}:00"),
        "by_market_condition": by_tags(ts, "market_conditions"),
    }


def by_tags(trades: list[dict], key: str) -> dict:
    """A trade counts under every tag its session carries (SOW 12.3); untagged trades under 'untagged'."""
    g = defaultdict(list)
    for t in trades:
        for tag in t.get(key) or (["untagged"] if key in t else []):
            g[tag].append(t)
    return {k: _group(v) for k, v in sorted(g.items())}

