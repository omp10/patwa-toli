"""Runs all ten parameters on one set of inputs (SOW 3.2). Pure: no I/O."""
from dataclasses import dataclass
from datetime import datetime

from app.analysis.inputs import AnalysisInputs
from app.analysis.params import contract_params, eps, heavyweights, india_vix, open_interest
from app.analysis.selection import Selection, select
from app.analysis.types import PARAMETERS, Reading
from app.strategy.config import StrategyConfig


@dataclass
class AnalysisResult:
    ts: datetime
    timeframe: str
    readings: dict[str, Reading]
    selections: dict[str, Selection]
    flags: list[str]
    summary: dict

    def to_dict(self) -> dict:
        return {"ts": self.ts.isoformat(), "timeframe": self.timeframe,
                "readings": {k: r.to_dict() for k, r in self.readings.items()},
                "selections": {k: s.to_dict() for k, s in self.selections.items()},
                "flags": self.flags, "summary": self.summary}


NIFTY_RULE_KEYS = ("ts", "open", "high", "low", "close", "ready", "wma_fast", "wma_slow", "ema_trend", "atr",
                   "body_pct", "direction", "bullish_candle", "bearish_candle", "closes_above_prev_high",
                   "closes_below_prev_low", "swing_high", "swing_low", "bos", "sweep")


def _higher_trend(mtf: dict | None) -> str | None:
    if not mtf:
        return None
    return ((mtf.get("views") or {}).get(mtf.get("higher")) or {}).get("trend")


def run(x: AnalysisInputs, cfg: StrategyConfig) -> AnalysisResult:
    a = cfg.analysis
    ce = select("CE", x, cfg.contract, cfg.risk)
    pe = select("PE", x, cfg.contract, cfg.risk)
    readings: dict[str, Reading] = {
        "open_interest": open_interest.analyse(x, a.oi),
        "heavyweights": heavyweights.analyse(x, a.heavyweights, cfg.indicators.high_rel_volume),
        "india_vix": india_vix.analyse(x, a.vix, cfg.contract.iv_rv[1]),
        "delta": contract_params.greek_reading("delta", "delta", ce, pe),
        "gamma": contract_params.greek_reading("gamma", "gamma", ce, pe),
        "theta": contract_params.greek_reading("theta", "theta", ce, pe),
        "vega": contract_params.greek_reading("vega", "vega", ce, pe),
        "atm_itm": contract_params.atm_itm_reading(ce, pe),
        "eps": eps.analyse(x, a.eps),
    }
    assert list(readings) == PARAMETERS
    flags = sorted({f for r in readings.values() for f in r.flags})
    if x.data_blocked:
        flags.insert(0, "NO_TRADE:data_quality")
    summary = {"spot": x.spot, "expiry": x.expiry.isoformat() if x.expiry else None,
               "chain_ts": x.chain_ts.isoformat() if x.chain_ts else None,
               "chain_prev_ts": x.chain_prev_ts.isoformat() if x.chain_prev_ts else None,
               "atm_iv": x.atm_iv, "vix": x.vix, "realized_vol": x.realized_vol,
               "nifty_atr": (x.nifty or {}).get("atr"),   # active timeframe; used by the ATR stop
               # candle values the strategy rules can test (app/strategy/rule_fields.py)
               "nifty": {k: (x.nifty or {}).get(k) for k in NIFTY_RULE_KEYS} if x.nifty else None,
               "future": {k: x.future.get(k) for k in ("close", "vwap", "rel_volume")} if x.future else None,
               "higher_trend": _higher_trend(x.mtf),
               "available": [k for k, r in readings.items() if r.available],
               "unavailable": {k: r.reason for k, r in readings.items() if not r.available},
               "strategy_version": cfg.version}
    return AnalysisResult(x.now, x.timeframe, readings, {"CE": ce, "PE": pe}, flags, summary)
