"""Parameters 04-09 - Delta, Gamma, Theta, Vega, ATM/ITM (SOW 5 P04-P09).

Greeks are NOT direction signals (SOW 6.3). Each reading answers: "does the contract we
would buy for this direction have a suitable <greek> profile?" Bullish side = CALL
selection, bearish side = PUT selection."""
from app.analysis.selection import Selection
from app.analysis.types import Evidence, Reading


def _pick(sel: Selection):
    return sel.chosen or sel.atm


def greek_reading(name: str, check: str, ce: Selection, pe: Selection) -> Reading:
    a, b = _pick(ce), _pick(pe)
    if not a and not b:
        return Reading.unavailable(name, "no contracts to evaluate")
    bull = a.checks[check].score if a else 0.0
    bear = b.checks[check].score if b else 0.0
    ev = [Evidence(f"CE {a.quote.strike:.0f}" if a else "CE", 0, 1, a.checks[check].detail if a else "none"),
          Evidence(f"PE {b.quote.strike:.0f}" if b else "PE", 0, 1, b.checks[check].detail if b else "none")]
    return Reading.sides(name, bull, bear, {"call": a.quote.symbol if a else None,
                                            "put": b.quote.symbol if b else None}, evidence=ev)


def atm_itm_reading(ce: Selection, pe: Selection) -> Reading:
    bull = ce.chosen.suitability / 100 if ce.chosen else 0.0
    bear = pe.chosen.suitability / 100 if pe.chosen else 0.0
    ev = [Evidence("CE", 0, 1, f"{ce.chosen.moneyness} {ce.chosen.quote.symbol}: {ce.reason}" if ce.chosen
                   else ce.reason),
          Evidence("PE", 0, 1, f"{pe.chosen.moneyness} {pe.chosen.quote.symbol}: {pe.reason}" if pe.chosen
                   else pe.reason)]
    return Reading.sides("atm_itm", bull, bear, {"call_score": bull * 100, "put_score": bear * 100}, evidence=ev)
