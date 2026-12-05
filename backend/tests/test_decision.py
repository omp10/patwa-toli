from app.analysis.types import PARAMETERS
from app.decision.engine import decide, effective_weights
from app.strategy.config import load_strategy_config

CFG = load_strategy_config()
TS = "2026-12-03T05:35:00+00:00"


def analysis(bull=0.9, bear=0.05, over=None, flags=(), trigger="close_10m", ce=(80, True), pe=(80, True)):
    over = over or {}
    readings = {}
    for p in PARAMETERS:
        avail, b, s = over.get(p, (True, bull, bear))
        readings[p] = {"parameter": p, "available": avail, "bullish": b, "bearish": s}

    def sel(side, spec):
        if spec is None:
            return {"side": side, "chosen": None, "reason": "no contract passes"}
        score, passed = spec
        return {"side": side, "reason": "ATM passes", "chosen": {
            "moneyness": "ATM", "suitability": score, "passed": passed,
            "quote": {"symbol": f"NIFTY24000{side}"}}}
    return {"ts": TS, "timeframe": "10m", "trigger": trigger, "flags": list(flags), "readings": readings,
            "selections": {"CE": sel("CE", ce), "PE": sel("PE", pe)}}


def test_weights_total_100_and_rescale_when_disabled():
    assert abs(sum(effective_weights(CFG).values()) - 100) < 1e-9
    cfg = CFG.model_copy(deep=True)
    cfg.decision.enabled = {"india_vix": False}
    w = effective_weights(cfg)
    assert "india_vix" not in w and abs(sum(w.values()) - 100) < 1e-9
    assert abs(w["open_interest"] - 20 * 100 / 95) < 1e-9


def test_a_plus_bullish_entry():
    d = decide(analysis(), CFG)
    assert d.condition == "BULLISH" and d.direction == "CALL" and d.classification == "A_PLUS"
    assert d.bullish_score == 90 and d.bearish_score == 5 and d.entry_permitted
    assert d.contract["quote"]["symbol"] == "NIFTY24000CE" and not d.required_confirmations
    assert set(d.supporting) == set(PARAMETERS)


def test_bands():
    assert decide(analysis(bull=0.8), CFG).classification == "QUALIFIED"
    assert decide(analysis(bull=0.8), CFG).entry_permitted
    w = decide(analysis(bull=0.7), CFG)
    assert w.condition == "BULLISH" and w.classification == "WATCH" and not w.entry_permitted
    assert any("must reach 75" in c for c in w.required_confirmations)


def test_provisional_reading_never_enters():
    d = decide(analysis(trigger="refresh"), CFG)
    assert d.condition == "BULLISH" and not d.entry_permitted
    assert any("candle close" in c for c in d.required_confirmations)


def test_neutral_when_scores_close_and_no_trade_when_weak():
    n = decide(analysis(bull=0.6, bear=0.5), CFG)
    assert n.condition == "NEUTRAL" and n.direction is None and not n.entry_permitted
    w = decide(analysis(bull=0.3, bear=0.1), CFG)
    assert w.condition == "NO_TRADE" and "below 65" in w.no_trade_reason


def test_hard_flags_and_required_parameters_block():
    d = decide(analysis(flags=["NO_TRADE:data_quality", "RISK:vix_spike"]), CFG)
    assert d.condition == "NO_TRADE" and d.classification == "NO_TRADE" and d.no_trade_reason == "data_quality"
    r = decide(analysis(over={"eps": (False, 0, 0)}), CFG)
    assert r.condition == "NO_TRADE" and "eps" in r.no_trade_reason
    risk_only = decide(analysis(flags=["RISK:vix_spike"]), CFG)   # warnings alone do not block
    assert risk_only.entry_permitted


def test_unavailable_parameter_scores_zero():
    d = decide(analysis(over={"open_interest": (False, 0, 0)}), CFG)
    assert d.bullish_score == 72 and d.classification == "WATCH" and d.missing == ["open_interest"]


def test_conflicting_parameter_penalised():
    d = decide(analysis(bull=0.95, bear=0.0, over={"eps": (True, 0.1, 0.9)}), CFG)
    assert d.conflicting == ["eps"] and d.conflict_penalty == 8.0
    raw = 0.95 * 80 + 0.1 * 20
    assert d.bullish_raw == raw and d.bullish_score == raw - 8
    assert any("conflicts: eps" in r for r in d.reasons)


def test_contract_must_pass_its_own_threshold():
    low = decide(analysis(ce=(55, True)), CFG)
    assert low.condition == "BULLISH" and not low.contract_ok and not low.entry_permitted
    none = decide(analysis(ce=None), CFG)
    assert not none.entry_permitted and any("no contract" in c for c in none.required_confirmations)


def test_bearish_uses_put():
    d = decide(analysis(bull=0.05, bear=0.9, ce=None), CFG)
    assert d.condition == "BEARISH" and d.direction == "PUT" and d.entry_permitted
    assert d.contract["quote"]["symbol"] == "NIFTY24000PE"
    import json
    json.dumps(d.to_dict())
