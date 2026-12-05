"""Parameter 10 - EPS entry conditions (SOW 5 P10). Completed candles only.
Contract, Greeks and risk checks from the SOW condition list are separate parameters/engines."""
from app.analysis.inputs import AnalysisInputs
from app.analysis.types import Evidence, Reading
from app.strategy.config import EPSConfig


def analyse(x: AnalysisInputs, cfg: EPSConfig) -> Reading:
    P = "eps"
    n, f, m = x.nifty, x.future, x.mtf
    if not n or not n.get("ready"):
        return Reading.unavailable(P, "indicators warming up")
    w = cfg.weights
    green, red = n["direction"] > 0, n["direction"] < 0
    relvol = f.get("rel_volume") if f else None
    fut_vwap = (f["close"] > f["vwap"]) if f and f.get("vwap") else None
    higher = None
    if m:
        hv = m["views"].get(m["higher"], {})
        higher = hv.get("trend")

    def cond(name, bull, bear, detail):
        return name, bool(bull), bool(bear), detail

    conds = [
        cond("wma_cross", n["wma_fast"] > n["wma_slow"], n["wma_fast"] < n["wma_slow"],
             f"WMA3 {n['wma_fast']:.1f} vs WMA10 {n['wma_slow']:.1f}"),
        cond("ema", n["close"] > n["ema_trend"], n["close"] < n["ema_trend"],
             f"close {n['close']:.1f} vs EMA50 {n['ema_trend']:.1f}"),
        cond("vwap", fut_vwap is True, fut_vwap is False,
             "future vs its VWAP: " + ("n/a" if fut_vwap is None else "above" if fut_vwap else "below")),
        cond("volume", relvol is not None and relvol >= 1 and green, relvol is not None and relvol >= 1 and red,
             f"future rel. volume {relvol:.2f}" if relvol is not None else "volume n/a"),
        cond("candle", n["bullish_candle"], n["bearish_candle"],
             "strong bullish candle" if n["bullish_candle"] else "strong bearish candle" if n["bearish_candle"]
             else "no strong candle"),
        cond("trigger", n["closes_above_prev_high"] or n["bos"] > 0, n["closes_below_prev_low"] or n["bos"] < 0,
             "close vs previous high/low and structure"),
        cond("higher_tf", higher in ("BULLISH", "NEUTRAL"), higher in ("BEARISH", "NEUTRAL"),
             f"{m['higher'] if m else 'higher TF'} trend {higher or 'n/a'}"),
        cond("structure", n["bos"] > 0 or n["sweep"] > 0, n["bos"] < 0 or n["sweep"] < 0,
             f"BOS {n['bos']:+d}, sweep {n['sweep']:+d}"),
    ]
    total = sum(w[c[0]] for c in conds)
    bull = sum(w[c[0]] for c in conds if c[1]) / total
    bear = sum(w[c[0]] for c in conds if c[2]) / total
    ev = [Evidence(name, (1 if b else 0) - (1 if s else 0), w[name], d) for name, b, s, d in conds]
    return Reading.sides(P, bull, bear, {"candle_ts": n["ts"], "timeframe": x.timeframe,
                                         "met_bull": [c[0] for c in conds if c[1]],
                                         "met_bear": [c[0] for c in conds if c[2]]}, evidence=ev)
