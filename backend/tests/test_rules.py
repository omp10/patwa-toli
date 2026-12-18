"""Strategy rules (rule builder): validation, evaluation and how each mode changes a decision."""
import pytest
from pydantic import ValidationError

from app.decision.engine import decide
from app.strategy.config import RulesConfig, StrategyConfig, load_strategy_config
from app.strategy.rule_fields import FIELDS
from app.strategy.store import diff
from tests.test_decision import analysis

BASE = load_strategy_config()
NIFTY = {"close": 24100.0, "ema_trend": 24000.0, "wma_fast": 24090.0, "wma_slow": 24050.0, "direction": 1,
         "bullish_candle": True, "bearish_candle": False, "bos": 1, "sweep": 0, "body_pct": 0.7}


def market(**kw):
    """test_decision.analysis() plus the candle values rules read (TS is 11:05 IST)."""
    nifty = {**NIFTY, **kw.pop("nifty", {})}
    a = analysis(**kw)
    a["summary"] = {"spot": 24100.0, "vix": 14.0, "nifty": nifty, "future": {"close": 24130.0, "vwap": 24110.0,
                    "rel_volume": 1.4}, "higher_trend": "BULLISH", "atm_iv": 13.0, "realized_vol": 0.11}
    return a


def cfg(mode, *rules):
    return BASE.model_copy(update={"rules": RulesConfig.model_validate({"mode": mode, "rules": list(rules)})})


def rule(name, action, *conds, match="all", enabled=True):
    return {"name": name, "action": action, "match": match, "enabled": enabled,
            "conditions": [dict(zip(("field", "op", "value"), c)) if not isinstance(c, dict) else c for c in conds]}


ABOVE_EMA = {"field": "nifty.close", "op": ">", "other": "nifty.ema_trend"}
BELOW_EMA = {"field": "nifty.close", "op": "<", "other": "nifty.ema_trend"}


# ---- validation -------------------------------------------------------------
@pytest.mark.parametrize("cond, msg", [
    ({"field": "nope", "op": ">", "value": 1}, "unknown field"),
    ({"field": "nifty.bullish_candle", "op": ">", "value": True}, "cannot be used"),
    ({"field": "vix", "op": ">", "value": "high"}, "needs a number"),
    ({"field": "vix", "op": ">", "value": True}, "needs a number"),
    ({"field": "nifty.colour", "op": "==", "value": "blue"}, "must be one of"),
    ({"field": "time", "op": ">", "value": "25:00"}, "HH:MM"),
    ({"field": "vix", "op": ">"}, "give a value"),
    ({"field": "vix", "op": ">", "value": 1, "other": "spot"}, "not both"),
    ({"field": "nifty.colour", "op": "==", "other": "spot"}, "only numbers"),
    ({"field": "vix", "op": ">", "value": 1, "extra": 2}, "Extra inputs"),
])
def test_bad_conditions_are_rejected(cond, msg):
    with pytest.raises(ValidationError, match=msg):
        RulesConfig.model_validate({"mode": "confirm", "rules": [rule("r", "BLOCK", cond)]})


def test_rules_config_checks():
    with pytest.raises(ValidationError, match="unique"):
        RulesConfig.model_validate({"rules": [rule("A", "BLOCK", ("vix", ">", 1)), rule("a", "BLOCK", ("vix", ">", 2))]})
    with pytest.raises(ValidationError, match="at least one enabled BUY"):
        RulesConfig.model_validate({"mode": "only", "rules": [rule("b", "BLOCK", ("vix", ">", 1))]})
    # YAML reads an unquoted 10:30 as the number 630: it is turned back into a time
    rc = RulesConfig.model_validate({"rules": [rule("t", "BLOCK", ("time", ">=", 630))]})
    assert rc.rules[0].conditions[0].value == "10:30"


def test_seed_config_has_rules_off_and_old_configs_still_load():
    assert BASE.rules.mode == "off" and BASE.rules.rules == []
    old = BASE.model_dump(mode="json")
    old.pop("rules")
    assert StrategyConfig.model_validate(old).rules.mode == "off"


# ---- modes ------------------------------------------------------------------
def test_off_ignores_rules_and_matches_the_score_decision():
    d = decide(market(), cfg("off", rule("p", "BUY_PUT", BELOW_EMA)))
    assert d.to_dict() == {**decide(market(), BASE).to_dict()}
    assert d.condition == "BULLISH" and d.entry_permitted and d.rules == []


def test_confirm_needs_a_matching_rule_for_the_score_direction():
    ok = decide(market(), cfg("confirm", rule("trend call", "BUY_CALL", ABOVE_EMA, ("future.rel_volume", ">=", 1.2))))
    assert ok.entry_permitted and ok.rules[0]["matched"]
    no = decide(market(nifty={"close": 23900.0}), cfg("confirm", rule("trend call", "BUY_CALL", ABOVE_EMA)))
    assert no.condition == "BULLISH" and not no.entry_permitted
    assert "a BUY CALL rule must match" in no.required_confirmations
    # a PUT rule matching does not confirm a CALL
    put = decide(market(nifty={"close": 23900.0}), cfg("confirm", rule("put", "BUY_PUT", BELOW_EMA)))
    assert not put.entry_permitted


def test_confirm_with_only_block_rules_is_a_pure_filter():
    c = cfg("confirm", rule("calm only", "BLOCK", ("vix", ">", 22)))
    assert decide(market(), c).entry_permitted
    hot = market()
    hot["summary"]["vix"] = 25.0
    d = decide(hot, c)
    assert not d.entry_permitted and "blocked by rule: calm only" in d.required_confirmations


def test_rules_only_direction_comes_from_the_rule():
    c = cfg("only", rule("put on weakness", "BUY_PUT", BELOW_EMA), rule("call on strength", "BUY_CALL", ABOVE_EMA,
                                                                        ("time", ">=", "09:45")))
    # scores lean bearish, but the CALL rule matches: rules decide
    d = decide(market(bull=0.1, bear=0.9), c)
    assert d.condition == "BULLISH" and d.direction == "CALL" and d.entry_permitted
    assert d.contract["quote"]["symbol"] == "NIFTY24000CE" and d.classification == "QUALIFIED"
    assert d.bearish_score > d.bullish_score            # scores still shown for information
    p = decide(market(nifty={"close": 23900.0}), c)
    assert p.direction == "PUT" and p.contract["quote"]["symbol"] == "NIFTY24000PE"


def test_rules_only_no_match_or_disagreement_is_neutral():
    c = cfg("only", rule("late call", "BUY_CALL", ("time", ">=", "14:00")))
    d = decide(market(), c)
    assert d.condition == "NEUTRAL" and not d.entry_permitted and "no BUY rule matched" in d.reasons
    both = cfg("only", rule("c", "BUY_CALL", ABOVE_EMA), rule("p", "BUY_PUT", ("vix", "<", 20)))
    d = decide(market(), both)
    assert d.condition == "NEUTRAL" and "rules disagree" in d.reasons[0]


def test_rules_never_bypass_the_safety_checks():
    c = cfg("only", rule("always", "BUY_CALL", ("vix", ">", 0)))
    assert decide(market(flags=["NO_TRADE:vix_abnormal"]), c).condition == "NO_TRADE"
    assert not decide(market(trigger="refresh"), c).entry_permitted           # wait for candle close
    assert not decide(market(ce=(40, True)), c).entry_permitted               # contract below its threshold
    assert decide(market(over={"eps": (False, 0, 0)}), c).condition == "NO_TRADE"   # required check missing


def test_missing_data_makes_a_condition_false_and_disabled_rules_are_skipped():
    a = market()
    a["summary"]["future"] = None
    d = decide(a, cfg("confirm", rule("vol", "BUY_CALL", ("future.rel_volume", ">", 1)),
                      rule("off", "BLOCK", ("vix", ">", 0), enabled=False)))
    assert [r["name"] for r in d.rules] == ["vol"]
    assert d.rules[0]["checks"][0]["left"] is None and d.rules[0]["checks"][0]["ok"] is None
    assert not d.entry_permitted


def test_any_match_and_every_field_reads_without_error():
    d = decide(market(), cfg("confirm", rule("any", "BUY_CALL", ("vix", ">", 99), ("nifty.colour", "==", "green"),
                                         match="any")))
    assert d.rules[0]["matched"] and d.entry_permitted
    from app.decision.rules import context
    ctx = context(market(), 80, 20, 60)
    values = {f.id: f.get(ctx) for f in FIELDS.values()}
    assert values["time"] == "11:05" and values["higher_trend"] == "up" and values["nifty.structure_break"] == "up"
    assert values["score.gap"] == 60 and values["check.eps.up"] == 90 and values["iv_rv"] == pytest.approx(1.1818, 1e-3)


def test_diff_names_the_rule_setting_that_changed():
    a = cfg("confirm", rule("r", "BLOCK", ("vix", ">", 20))).model_dump(mode="json")
    b = cfg("confirm", rule("r", "BLOCK", ("vix", ">", 22))).model_dump(mode="json")
    assert diff(a, b) == [{"path": "rules.rules.0.conditions.0.value", "old": 20.0, "new": 22.0}]


# ---- API ----------------------------------------------------------------------
from tests.test_dashboard_api import client, login  # noqa: E402,F401  (fixture)


async def test_rule_fields_and_testing_draft_rules_against_the_market(client):
    import json
    h = await login(client)
    meta = (await client.get("/api/config/rule-fields", headers=h)).json()
    ids = {f["id"]: f for f in meta["fields"]}
    assert ids["nifty.colour"]["kind"] == "choice" and ids["nifty.colour"]["options"][0]["value"] == "green"
    assert meta["ops"]["yesno"] == ["=="]

    draft = {"rules": {"mode": "confirm", "rules": [rule("trend call", "BUY_CALL", ABOVE_EMA)]}}
    r = await client.post("/api/config/rules/test", headers=h, json={"config": draft, "note": "test"})
    assert r.status_code == 409                               # no analysis yet
    await client.redis.set("analysis:latest", json.dumps(market()))
    r = (await client.post("/api/config/rules/test", headers=h, json={"config": draft, "note": "test"})).json()
    assert r["rule_mode"] == "confirm" and r["rules"][0]["matched"] and r["entry_permitted"]
    bad = {"rules": {"mode": "only", "rules": [rule("b", "BLOCK", ("vix", ">", 1))]}}
    r = await client.post("/api/config/rules/test", headers=h, json={"config": bad, "note": "test"})
    assert r.status_code == 400 and "at least one enabled BUY" in r.text


async def test_rules_upload_save_and_version(client):
    h = await login(client)
    text = """
rules:
  mode: confirm
  rules:
    - name: Calm market only
      action: BLOCK
      conditions:
        - {field: vix, op: ">", value: 22}
        - {field: time, op: ">=", value: 14:30}
"""
    r = (await client.post("/api/config/strategy/parse", headers=h, json={"text": text})).json()
    paths = {c["path"]: c["new"] for c in r["changes"]}
    assert paths["rules.mode"] == "confirm" and paths["rules.rules.0.conditions.1.value"] == "14:30"
    saved = await client.put("/api/config/strategy", headers=h, json={"config": r["config"], "note": "add a block rule"})
    assert saved.status_code == 200, saved.text
    cfg = (await client.get("/api/config/strategy", headers=h)).json()
    assert cfg["rules"]["rules"][0]["name"] == "Calm market only"
    typo = "rules:\n  rules:\n    - {name: x, action: BLOCK, conditions: [{field: vix, op: '>', valeu: 2}]}\n"
    r = await client.post("/api/config/strategy/parse", headers=h, json={"text": typo})
    assert r.status_code == 400 and "valeu" in r.text
