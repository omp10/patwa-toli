"""Backtest results (SOW 12.5) and validation views (SOW 12.6).

There is no parameter optimiser here, so 'walk-forward' means checking that results hold up
window after window, and 'out-of-sample' means comparing the earlier sessions with the later,
held-back ones. To validate a tuned configuration properly, tune on the in-sample sessions only,
then run the unchanged configuration on the out-of-sample range."""
import json
import math
from datetime import date

from app.backtest.engine import Output, trade_rows
from app.performance.metrics import compute

KEYS = ("trades", "win_rate", "net_pnl", "gross_pnl", "total_costs", "profit_factor", "expectancy", "avg_r",
        "max_drawdown", "max_consecutive_losses", "avg_holding_minutes")


def _brief(trades: list[dict], capital: float) -> dict:
    s = compute(trades, capital)["summary"]
    return {k: s[k] for k in KEYS}


def _on(t: dict, days: set[date]) -> bool:
    return t["entry_ts"].date() in days if hasattr(t["entry_ts"], "date") else False


def build(out: Output, capital: float, primary_tf: str, oos_pct: float = 30, wf_sessions: int = 5,
          live_trades: list[dict] | None = None, data_sources: list[str] | None = None) -> tuple[dict, list[dict]]:
    from app.marketdata.clock import IST
    rows = trade_rows(out)
    for r in rows:
        r["_day"] = r["entry_ts"].astimezone(IST).date()
    days = sorted(out.day_tags)
    results: dict = {"timeframes": {}, "comparison": [], "coverage": out.coverage,
                     "data_sources": sorted(data_sources or []), "primary_timeframe": primary_tf,
                     "sessions": [{"date": d.isoformat(), "conditions": out.day_tags[d]} for d in days]}
    for tf, book in out.books.items():
        tr = [r for r in rows if r["timeframe"] == tf]
        res = compute(tr, capital, book.signals)
        res["decisions_evaluated"] = out.decisions.get(tf, 0)
        res["entries_blocked"] = dict(sorted(book.blocked.items(), key=lambda kv: -kv[1]))
        res["orders_rejected"] = book.rejected
        results["timeframes"][tf] = res
        results["comparison"].append({"timeframe": tf, "signals": book.signals, **_brief(tr, capital)})

    # validation (SOW 12.6)
    cut = math.ceil(len(days) * (1 - oos_pct / 100)) if days else 0
    ins, oos = set(days[:cut]), set(days[cut:])
    windows = [days[i:i + wf_sessions] for i in range(0, len(days), wf_sessions)] if wf_sessions else []
    val = {"out_of_sample_pct": oos_pct,
           "in_sample": {"from": days[0].isoformat() if ins else None, "to": days[cut - 1].isoformat() if ins else None},
           "out_of_sample": {"from": days[cut].isoformat() if oos else None, "to": days[-1].isoformat() if oos else None},
           "by_timeframe": {}}
    for tf in out.books:
        tr = [r for r in rows if r["timeframe"] == tf]
        val["by_timeframe"][tf] = {
            "in_sample": _brief([r for r in tr if r["_day"] in ins], capital),
            "out_of_sample": _brief([r for r in tr if r["_day"] in oos], capital),
            "walk_forward": [{"from": w[0].isoformat(), "to": w[-1].isoformat(),
                              **_brief([r for r in tr if r["_day"] in set(w)], capital)} for w in windows]}
    results["validation"] = val
    if live_trades is not None:
        bt = [r for r in rows if r["timeframe"] == primary_tf]
        results["live_comparison"] = {"timeframe": primary_tf, "backtest": _brief(bt, capital),
                                      "paper": _brief(live_trades, capital)}
    warn = []
    cov = out.coverage
    if not cov.get("with_chain"):
        warn.append("No option-chain history in this range: decisions were evaluated but no trade could be "
                    "simulated. Record chains (the market-data worker does this live) or import purchased data.")
    elif cov["with_chain"] < cov["decision_points"]:
        warn.append(f"Option-chain history covers {cov['with_chain']} of {cov['decision_points']} decision points.")
    if "synthetic" in (data_sources or []):
        warn.append("Uses SYNTHETIC option chains generated from mock prices: tests the machinery, not the strategy.")
    if any(src.endswith("_history") for src in (data_sources or [])):
        warn.append("Uses option chains REBUILT from 1-minute option candles: prices are real, but bid/ask is "
                    "modeled, depth and OI are unknown (liquidity judged on volume) and fills assume the "
                    "candle close. Treat results as indicative; recorded live chains are more faithful.")
    if cov.get("missing_nifty_minutes"):
        warn.append(f"{cov['missing_nifty_minutes']} NIFTY session minutes had no 1m bar.")
    results["warnings"] = warn
    for r in rows:
        r.pop("_day")
    return json.loads(json.dumps(results, default=str)), rows
