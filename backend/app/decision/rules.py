"""Strategy rules (rule builder): evaluate data-only rules against one analysis result. Pure: no I/O."""
import operator
from datetime import datetime, timezone

from app.marketdata.clock import IST
from app.strategy.config import Rule
from app.strategy.rule_fields import FIELDS

OPS = {">": operator.gt, ">=": operator.ge, "<": operator.lt, "<=": operator.le, "==": operator.eq, "!=": operator.ne}


def _hhmm(ts: str | None) -> str | None:
    if not ts:
        return None
    t = datetime.fromisoformat(ts)
    return (t if t.tzinfo else t.replace(tzinfo=timezone.utc)).astimezone(IST).strftime("%H:%M")


def context(analysis: dict, up: float, down: float, gap: float) -> dict:
    s = analysis.get("summary") or {}
    return {"nifty": s.get("nifty") or {}, "future": s.get("future") or {}, "summary": s,
            "readings": analysis.get("readings") or {}, "time": _hhmm(analysis.get("ts")),
            "scores": {"up": round(up, 2), "down": round(down, 2), "gap": round(gap, 2)}}


def evaluate(rule: Rule, ctx: dict) -> dict:
    checks = []
    for c in rule.conditions:
        left = FIELDS[c.field].get(ctx)
        right = FIELDS[c.other].get(ctx) if c.other else c.value
        try:
            ok = None if left is None or right is None else bool(OPS[c.op](left, right))
        except TypeError:          # e.g. a stored value of an unexpected type
            ok = None
        checks.append({"field": c.field, "op": c.op, "other": c.other, "value": c.value,
                       "left": left, "right": right, "ok": ok})
    hits = [ch["ok"] is True for ch in checks]
    matched = all(hits) if rule.match == "all" else any(hits)
    return {"name": rule.name, "action": rule.action, "match": rule.match, "matched": matched, "checks": checks}
