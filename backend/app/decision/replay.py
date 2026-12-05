"""Decision replay (SOW 14.5): re-run a stored decision from its stored inputs and configuration.

With the original configuration the result must match exactly (proof of reproducibility).
With another configuration version or overrides it answers "what would this setting have decided?"."""
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.analysis import snapshot
from app.analysis.engine import run
from app.db.models import AnalysisRun, ConfigVersion, Decision as DecisionRow
from app.decision.engine import decide
from app.strategy.config import StrategyConfig

FIELDS = ("condition", "direction", "classification", "bullish_score", "bearish_score", "score_difference",
          "conflict_penalty", "contract_score", "entry_permitted", "no_trade_reason")


def _deep_merge(a: dict, b: dict) -> dict:
    out = dict(a)
    for k, v in (b or {}).items():
        out[k] = _deep_merge(out[k], v) if isinstance(v, dict) and isinstance(out.get(k), dict) else v
    return out


def _view(d: dict) -> dict:
    v = {k: d.get(k) for k in FIELDS}
    v["contract"] = ((d.get("contract") or {}).get("quote") or {}).get("symbol")
    v["params"] = {p["parameter"]: [round(p["bullish_points"], 4), round(p["bearish_points"], 4)]
                   for p in d.get("params", [])}
    v["reasons"] = d.get("reasons", [])
    return v


def _same(a, b) -> bool:
    if isinstance(a, float) or isinstance(b, float):
        return a is not None and b is not None and abs(a - b) < 1e-6
    return a == b


def compare(orig: dict, new: dict) -> list[dict]:
    out = [{"field": k, "original": orig[k], "replayed": new[k]} for k in FIELDS + ("contract",)
           if not _same(orig[k], new[k])]
    for p in sorted(set(orig["params"]) | set(new["params"])):
        if orig["params"].get(p) != new["params"].get(p):
            out.append({"field": f"params.{p}", "original": orig["params"].get(p), "replayed": new["params"].get(p)})
    return out


async def replay(sessions: async_sessionmaker[AsyncSession], decision_id: str, config_version_id: int | None = None,
                 overrides: dict | None = None) -> dict:
    async with sessions() as s:
        dec = await s.get(DecisionRow, decision_id)
        if not dec:
            raise LookupError("decision not found")
        ar = await s.get(AnalysisRun, dec.analysis_run_id) if dec.analysis_run_id else None
        vid = config_version_id or dec.config_version_id
        cv = await s.get(ConfigVersion, vid) if vid else None
    if cv is None:
        raise LookupError("the configuration version of this decision is not stored")
    cfg = StrategyConfig.model_validate(_deep_merge(cv.config, overrides or {}))
    original = dict(dec.detail)
    trigger = original.get("trigger") or dec.trigger
    if ar is not None and ar.inputs:
        mode = "full"                      # inputs -> ten parameters -> decision
        res = run(snapshot.load(ar.inputs), cfg)
        analysis = {**res.to_dict(), "trigger": trigger}
    elif ar is not None:
        mode = "decision_only"             # older decisions: stored parameter readings -> decision
        analysis = {"ts": ar.ts.isoformat(), "timeframe": ar.timeframe, "readings": ar.readings,
                    "selections": ar.selections, "flags": ar.flags, "summary": ar.summary, "trigger": trigger}
    else:
        raise LookupError("no analysis record is linked to this decision")
    new = decide(analysis, cfg, trigger).to_dict()
    o, n = _view(original), _view(new)
    diffs = compare(o, n)
    same_config = config_version_id in (None, dec.config_version_id) and not overrides
    return {"decision_id": decision_id, "ts": dec.ts, "mode": mode, "config_version_id": cv.id,
            "config_version": cv.version or cv.config.get("version"), "original_config_version_id": dec.config_version_id,
            "what_if": not same_config, "reproduced": not diffs if same_config else None,
            "differences": diffs, "original": o, "replayed": n}
