"""Active strategy configuration (SOW 18, 14.5).

The database holds every version; the newest row is the one in force. strategy.yaml is the seed:
it is loaded when the table is empty, or when its `version` string has never been loaded before
(so a developer who edits the file must bump `version`, and that replaces dashboard edits).
Dashboard edits create new rows with the user, a note and the field-by-field diff."""
import json
from typing import Any

from pydantic import ValidationError
from redis.asyncio import Redis
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.db.models import AuditLog, ConfigVersion
from app.strategy.config import StrategyConfig, load_strategy_config

CHANNEL = "config:changed"
# sections read only when a worker starts; everything else reloads live
RESTART_SECTIONS = {"timeframes": ["candles", "analysis"], "indicators": ["candles"], "greeks": ["marketdata"]}


def flatten(d: Any, prefix: str = "") -> dict[str, Any]:
    """Lists of mappings (strategy rules and their conditions) are flattened by position, so a diff
    names the one setting that changed; other lists (e.g. target_rr) stay single values."""
    if isinstance(d, dict):
        out: dict[str, Any] = {}
        for k, v in d.items():
            out.update(flatten(v, f"{prefix}.{k}" if prefix else str(k)))
        return out
    if isinstance(d, list) and d and all(isinstance(x, dict) for x in d):
        out = {}
        for i, x in enumerate(d):
            out.update(flatten(x, f"{prefix}.{i}"))
        return out
    return {prefix: d}


def diff(old: dict, new: dict) -> list[dict]:
    a, b = flatten(old), flatten(new)
    return [{"path": k, "old": a.get(k), "new": b.get(k)} for k in sorted(a.keys() | b.keys()) if a.get(k) != b.get(k)]


def restart_needed(changes: list[dict]) -> list[str]:
    return sorted({svc for c in changes for sec, svcs in RESTART_SECTIONS.items()
                   if c["path"].split(".")[0] == sec for svc in svcs})


async def _lock(s: AsyncSession) -> None:
    if s.bind.dialect.name == "postgresql":   # several workers start together; seed only once
        await s.execute(text("SELECT pg_advisory_xact_lock(727101)"))


async def _latest(s: AsyncSession) -> ConfigVersion | None:
    return (await s.execute(select(ConfigVersion).order_by(ConfigVersion.id.desc()).limit(1))).scalar_one_or_none()


async def active_config(sessions: async_sessionmaker[AsyncSession]) -> tuple[int, StrategyConfig]:
    seed = load_strategy_config()
    async with sessions() as s:
        await _lock(s)
        last = await _latest(s)
        seen = (await s.execute(select(ConfigVersion.id).where(ConfigVersion.source == "yaml",
                                                               ConfigVersion.version == seed.version).limit(1))
                ).first()
        if last is None or not seen:
            snap = seed.model_dump(mode="json")
            last = ConfigVersion(config=snap, version=seed.version, source="yaml", note="loaded from strategy.yaml",
                                 diff=diff(last.config, snap) if last else None)
            s.add(last)
        await s.commit()
        return last.id, StrategyConfig.model_validate(last.config)


async def save_config(sessions: async_sessionmaker[AsyncSession], r: Redis | None, new: dict, user_id: str | None,
                      note: str, source: str = "admin") -> tuple[ConfigVersion, list[str]]:
    """Validate, version, audit and announce a new configuration. Raises ValueError on bad input."""
    try:
        cfg = StrategyConfig.model_validate(new)
    except ValidationError as e:
        raise ValueError("; ".join(f"{'.'.join(map(str, x['loc']))}: {x['msg']}" for x in e.errors())) from e
    async with sessions() as s:
        await _lock(s)
        cur = await _latest(s)
        old = cur.config if cur else {}
        base = (cur.version if cur and cur.version else old.get("version", cfg.version)).split("+")[0]
        snap = cfg.model_dump(mode="json")
        snap["version"] = base
        changes = diff({**old, "version": base}, snap)
        if not changes:
            raise ValueError("no changes")
        row = ConfigVersion(config=snap, source=source, note=note, diff=changes, user_id=user_id)
        s.add(row)
        await s.flush()
        row.version = f"{base}+{row.id}"
        row.config = {**snap, "version": row.version}
        restart = restart_needed(changes)
        s.add(AuditLog(user_id=user_id, action="config_change",
                       detail={"config_version_id": row.id, "version": row.version, "source": source, "note": note,
                               "changes": changes, "restart_required": restart}))
        await s.commit()
    if r is not None:
        await r.publish(CHANNEL, json.dumps({"id": row.id, "version": row.version, "restart_required": restart}))
    return row, restart
