"""The values a strategy rule can test (the rule builder's field list).

Every value is read from the analysis result the decision engine receives, so rules behave the same
live, in backtests and in decision replay. A value that is missing (data not ready) makes its
condition false. Rules are data, never code: this list is the whole vocabulary."""
from dataclasses import dataclass, field as dc_field
from typing import Any, Callable, Literal

Kind = Literal["number", "yesno", "choice", "time"]

OPS: dict[str, list[str]] = {
    "number": [">", ">=", "<", "<=", "==", "!="],
    "time": [">", ">=", "<", "<=", "==", "!="],
    "yesno": ["=="],
    "choice": ["==", "!="],
}


@dataclass(frozen=True)
class RuleField:
    id: str
    label: str
    group: str
    kind: Kind
    get: Callable[[dict], Any]
    unit: str = ""
    help: str = ""
    options: list[tuple[str, str]] = dc_field(default_factory=list)   # (value, label) for choice

    def public(self) -> dict:
        return {"id": self.id, "label": self.label, "group": self.group, "kind": self.kind, "unit": self.unit,
                "help": self.help, "options": [{"value": v, "label": lbl} for v, lbl in self.options]}


def _key(src: str, key: str, scale: float = 1.0):
    def get(c: dict):
        v = (c.get(src) or {}).get(key)
        return round(v * scale, 6) if isinstance(v, (int, float)) and not isinstance(v, bool) else v
    return get


def _bool(src: str, key: str):
    def get(c: dict):
        v = (c.get(src) or {}).get(key)
        return None if v is None else bool(v)
    return get


def _sign(src: str, key: str, names: tuple[str, str, str]):
    """+1 / -1 / 0 -> names[0] / names[1] / names[2]."""
    def get(c: dict):
        v = (c.get(src) or {}).get(key)
        return None if v is None else names[0] if v > 0 else names[1] if v < 0 else names[2]
    return get


def _detail(param: str, key: str, scale: float = 1.0):
    def get(c: dict):
        r = (c.get("readings") or {}).get(param) or {}
        v = (r.get("details") or {}).get(key)
        return round(v * scale, 6) if isinstance(v, (int, float)) and not isinstance(v, bool) else v
    return get


def _side(param: str, side: str):
    def get(c: dict):
        r = (c.get("readings") or {}).get(param) or {}
        return round(r[side] * 100, 2) if r.get("available") and r.get(side) is not None else None
    return get


def _iv_rv(c: dict):
    s = c.get("summary") or {}
    iv, rv = s.get("atm_iv"), s.get("realized_vol")
    return round(iv / 100 / rv, 4) if iv and rv else None


TREND = {"BULLISH": "up", "BEARISH": "down", "NEUTRAL": "sideways"}
CHECKS = {"open_interest": "Open interest", "heavyweights": "Heavyweight stocks", "india_vix": "India VIX",
          "delta": "Delta", "gamma": "Gamma", "theta": "Theta", "vega": "Vega", "atm_itm": "ATM / ITM",
          "eps": "Entry pattern (EPS)"}

G_CANDLE, G_FUT, G_MKT, G_OI, G_CHECK, G_SCORE, G_TIME = (
    "NIFTY candle (trading timeframe)", "NIFTY future", "Market", "Option chain and stocks",
    "The 10 checks (0–100)", "Scores (0–100)", "Time")

_FIELDS: list[RuleField] = [
    RuleField("nifty.close", "NIFTY close", G_CANDLE, "number", _key("nifty", "close"), "pts"),
    RuleField("nifty.open", "NIFTY open", G_CANDLE, "number", _key("nifty", "open"), "pts"),
    RuleField("nifty.high", "NIFTY high", G_CANDLE, "number", _key("nifty", "high"), "pts"),
    RuleField("nifty.low", "NIFTY low", G_CANDLE, "number", _key("nifty", "low"), "pts"),
    RuleField("nifty.ema_trend", "EMA (trend)", G_CANDLE, "number", _key("nifty", "ema_trend"), "pts",
              "Period set in indicators.ema_trend (50 by default)"),
    RuleField("nifty.wma_fast", "WMA fast", G_CANDLE, "number", _key("nifty", "wma_fast"), "pts",
              "Period set in indicators.wma_fast (3 by default)"),
    RuleField("nifty.wma_slow", "WMA slow", G_CANDLE, "number", _key("nifty", "wma_slow"), "pts",
              "Period set in indicators.wma_slow (10 by default)"),
    RuleField("nifty.atr", "ATR", G_CANDLE, "number", _key("nifty", "atr"), "pts", "Average true range"),
    RuleField("nifty.swing_high", "Last swing high", G_CANDLE, "number", _key("nifty", "swing_high"), "pts"),
    RuleField("nifty.swing_low", "Last swing low", G_CANDLE, "number", _key("nifty", "swing_low"), "pts"),
    RuleField("nifty.body_pct", "Candle body (% of range)", G_CANDLE, "number", _key("nifty", "body_pct", 100), "%"),
    RuleField("nifty.colour", "Candle colour", G_CANDLE, "choice", _sign("nifty", "direction", ("green", "red", "flat")),
              options=[("green", "Green"), ("red", "Red"), ("flat", "Flat")]),
    RuleField("nifty.bullish_candle", "Strong bullish candle", G_CANDLE, "yesno", _bool("nifty", "bullish_candle"),
              help="Big green body with a small upper wick"),
    RuleField("nifty.bearish_candle", "Strong bearish candle", G_CANDLE, "yesno", _bool("nifty", "bearish_candle")),
    RuleField("nifty.closes_above_prev_high", "Closed above previous high", G_CANDLE, "yesno",
              _bool("nifty", "closes_above_prev_high")),
    RuleField("nifty.closes_below_prev_low", "Closed below previous low", G_CANDLE, "yesno",
              _bool("nifty", "closes_below_prev_low")),
    RuleField("nifty.structure_break", "Structure break", G_CANDLE, "choice", _sign("nifty", "bos", ("up", "down", "none")),
              help="Close broke the last swing high (up) or swing low (down)",
              options=[("up", "Up"), ("down", "Down"), ("none", "None")]),
    RuleField("nifty.sweep", "Liquidity sweep", G_CANDLE, "choice", _sign("nifty", "sweep", ("bullish", "bearish", "none")),
              options=[("bullish", "Bullish"), ("bearish", "Bearish"), ("none", "None")]),

    RuleField("future.close", "Future close", G_FUT, "number", _key("future", "close"), "pts"),
    RuleField("future.vwap", "Future VWAP", G_FUT, "number", _key("future", "vwap"), "pts"),
    RuleField("future.rel_volume", "Future volume (× average)", G_FUT, "number", _key("future", "rel_volume"), "×"),

    RuleField("spot", "NIFTY spot", G_MKT, "number", _key("summary", "spot"), "pts"),
    RuleField("vix", "India VIX", G_MKT, "number", _key("summary", "vix")),
    RuleField("vix.day_change_pct", "VIX change today", G_MKT, "number", _detail("india_vix", "day_change_pct"), "%"),
    RuleField("vix.window_change_pct", "VIX change (recent window)", G_MKT, "number",
              _detail("india_vix", "window_change_pct"), "%"),
    RuleField("atm_iv", "ATM implied volatility", G_MKT, "number", _key("summary", "atm_iv"), "%"),
    RuleField("realized_vol", "Realized volatility", G_MKT, "number", _key("summary", "realized_vol", 100), "%"),
    RuleField("iv_rv", "IV ÷ realized volatility", G_MKT, "number", _iv_rv, "×", "Above 1 means options are pricey"),
    RuleField("higher_trend", "Higher timeframe trend", G_MKT, "choice",
              lambda c: TREND.get((c.get("summary") or {}).get("higher_trend")),
              options=[("up", "Up"), ("down", "Down"), ("sideways", "Sideways")]),

    RuleField("oi.pcr", "Put-call ratio (PCR)", G_OI, "number", _detail("open_interest", "pcr")),
    RuleField("oi.pcr_change", "PCR change", G_OI, "number", _detail("open_interest", "pcr_change"),
              help="Change over the OI comparison interval"),
    RuleField("oi.support", "Biggest put OI strike (support)", G_OI, "number", _detail("open_interest", "support"), "pts"),
    RuleField("oi.resistance", "Biggest call OI strike (resistance)", G_OI, "number",
              _detail("open_interest", "resistance"), "pts"),
    RuleField("oi.futures", "Futures positioning", G_OI, "choice", _detail("open_interest", "futures"),
              options=[("long_buildup", "Long build-up"), ("short_covering", "Short covering"),
                       ("short_buildup", "Short build-up"), ("long_unwinding", "Long unwinding")]),
    RuleField("stocks.advancers", "Heavyweights up", G_OI, "number", _detail("heavyweights", "advancers")),
    RuleField("stocks.decliners", "Heavyweights down", G_OI, "number", _detail("heavyweights", "decliners")),
    RuleField("stocks.contribution_pct", "Heavyweights' weighted move", G_OI, "number",
              _detail("heavyweights", "weighted_contribution_pct"), "%"),

    *[f for p, name in CHECKS.items() for f in (
        RuleField(f"check.{p}.up", f"{name}: up reading", G_CHECK, "number", _side(p, "bullish")),
        RuleField(f"check.{p}.down", f"{name}: down reading", G_CHECK, "number", _side(p, "bearish")))],

    RuleField("score.up", "Up score", G_SCORE, "number", _key("scores", "up")),
    RuleField("score.down", "Down score", G_SCORE, "number", _key("scores", "down")),
    RuleField("score.gap", "Gap between scores", G_SCORE, "number", _key("scores", "gap")),

    RuleField("time", "Time of day (IST)", G_TIME, "time", lambda c: c.get("time"), help="Candle time, HH:MM"),
]

FIELDS: dict[str, RuleField] = {f.id: f for f in _FIELDS}
assert len(FIELDS) == len(_FIELDS), "duplicate rule field id"
