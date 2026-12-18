"""Strategy configuration (SOW 18): view, edit (admin), version history, diff, rollback, file export/import."""
import json
from datetime import datetime, timezone

import yaml
from fastapi import APIRouter, Depends, HTTPException, Query, Response
from pydantic import BaseModel, Field, ValidationError
from redis.asyncio import Redis
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import current_user, require_role
from app.core.redis import get_redis
from app.db.models import ConfigVersion, Role, User
from app.db.session import SessionLocal, get_db
from app.analysis.service import LATEST_KEY
from app.decision.engine import decide
from app.strategy.config import RulesConfig, StrategyConfig
from app.strategy.rule_fields import FIELDS as RULE_FIELDS, OPS as RULE_OPS
from app.strategy.store import active_config, diff, save_config

router = APIRouter(prefix="/api/config", tags=["config"], dependencies=[Depends(current_user)])
admin = require_role(Role.admin)


@router.get("/strategy")
async def strategy():
    vid, cfg = await active_config(SessionLocal)
    return {**cfg.model_dump(mode="json"), "_version_id": vid}


class ConfigIn(BaseModel):
    config: dict
    note: str = Field(min_length=3, max_length=500)


@router.put("/strategy")
async def update(body: ConfigIn, user: User = Depends(admin), r: Redis = Depends(get_redis)):
    body.config.pop("_version_id", None)
    try:
        row, restart = await save_config(SessionLocal, r, body.config, user.id, body.note)
    except ValueError as e:
        raise HTTPException(400, str(e))
    return {"id": row.id, "version": row.version, "changes": row.diff, "restart_required": restart}


@router.post("/strategy/preview")
async def preview(body: ConfigIn, _: User = Depends(admin)):
    """Diff against the active configuration without saving."""
    _, cfg = await active_config(SessionLocal)
    cur = cfg.model_dump(mode="json")
    new = {**body.config, "version": cur["version"]}
    new.pop("_version_id", None)
    try:   # catch bad values (e.g. an ATR multiplier outside 1-5) before the admin writes a note and saves
        StrategyConfig.model_validate(new)
    except ValidationError as e:
        raise HTTPException(400, "; ".join(f"{'.'.join(map(str, x['loc']))}: {x['msg']}" for x in e.errors()))
    return {"changes": diff(cur, new)}


@router.get("/versions")
async def versions(limit: int = Query(50, le=500), db: AsyncSession = Depends(get_db)):
    q = select(ConfigVersion, User.email).outerjoin(User, User.id == ConfigVersion.user_id) \
        .order_by(ConfigVersion.id.desc()).limit(limit)
    return [{"id": v.id, "ts": v.ts, "version": v.version or v.config.get("version"), "source": v.source,
             "note": v.note, "user": email, "changes": v.diff or []} for v, email in (await db.execute(q)).all()]


@router.get("/versions/{vid}")
async def version(vid: int, db: AsyncSession = Depends(get_db)):
    v = await db.get(ConfigVersion, vid)
    if not v:
        raise HTTPException(404, "Version not found")
    return {"id": v.id, "ts": v.ts, "version": v.version, "source": v.source, "note": v.note, "config": v.config,
            "changes": v.diff or []}


@router.post("/versions/{vid}/rollback")
async def rollback(vid: int, user: User = Depends(admin), r: Redis = Depends(get_redis),
                   db: AsyncSession = Depends(get_db)):
    v = await db.get(ConfigVersion, vid)
    if not v:
        raise HTTPException(404, "Version not found")
    try:
        row, restart = await save_config(SessionLocal, r, dict(v.config), user.id,
                                         f"rollback to version #{vid} ({v.version})", source="rollback")
    except ValueError as e:
        raise HTTPException(400, str(e))
    return {"id": row.id, "version": row.version, "changes": row.diff, "restart_required": restart}


# ---- strategy rules (rule builder) ----------------------------------------------
@router.get("/rule-fields")
async def rule_fields():
    """Everything the rule builder offers: the values a rule can test and the comparisons each allows."""
    return {"fields": [f.public() for f in RULE_FIELDS.values()], "ops": RULE_OPS}


@router.post("/rules/test")
async def test_rules(body: ConfigIn, _: User = Depends(admin), r: Redis = Depends(get_redis)):
    """Run the draft rules against the latest market analysis, without saving anything."""
    raw = await r.get(LATEST_KEY)
    if not raw:
        raise HTTPException(409, "no market analysis yet: the analysis worker has not run")
    _, cur = await active_config(SessionLocal)
    try:
        rc = RulesConfig.model_validate((body.config or {}).get("rules") or {})
    except ValidationError as e:
        raise HTTPException(400, "; ".join(f"{'.'.join(map(str, x['loc']))}: {x['msg']}" for x in e.errors()))
    analysis = json.loads(raw)
    d = decide(analysis, cur.model_copy(update={"rules": rc}), analysis.get("trigger")).to_dict()
    return {k: d[k] for k in ("ts", "timeframe", "condition", "direction", "classification", "bullish_score",
                              "bearish_score", "entry_permitted", "required_confirmations", "reasons",
                              "rule_mode", "rules")}


# ---- file export / import -------------------------------------------------------
MAX_FILE_BYTES = 256 * 1024


@router.get("/strategy/export")
async def export_strategy():
    """The active configuration as a YAML file (same layout as strategy.yaml), for editing offline."""
    vid, cfg = await active_config(SessionLocal)
    body = (f"# PATWA TOLI strategy configuration, version {cfg.version} (#{vid})\n"
            f"# Exported {datetime.now(timezone.utc):%Y-%m-%d %H:%M} UTC. Edit, then upload it on the Configuration page:\n"
            f"# the upload is checked and shown as a list of changes; nothing is saved until an admin confirms.\n"
            + yaml.safe_dump(cfg.model_dump(mode="json"), sort_keys=False, allow_unicode=True,
                             default_flow_style=None))   # short lists inline: target_rr: [1.0, 2.0]
    name = f"patwa-strategy-{cfg.version.replace('+', '-')}.yaml"
    return Response(body, media_type="application/x-yaml",
                    headers={"Content-Disposition": f'attachment; filename="{name}"'})


class FileIn(BaseModel):
    text: str = Field(max_length=MAX_FILE_BYTES)
    filename: str = ""


def _unknown_keys(given, model: dict, path: str = "") -> list[str]:
    """Settings in the file that the strategy does not have (Pydantic would drop them silently)."""
    if not isinstance(given, dict) or not isinstance(model, dict):
        return []
    out = []
    for k, v in given.items():
        p = f"{path}.{k}" if path else str(k)
        if k not in model:
            out.append(p)
        else:
            out += _unknown_keys(v, model[k], p)
    return out



def _merge(base: dict, over: dict) -> dict:
    """Deep merge: mappings merge key by key, anything else (numbers, lists) replaces."""
    out = dict(base)
    for k, v in over.items():
        out[k] = _merge(out[k], v) if isinstance(v, dict) and isinstance(out.get(k), dict) else v
    return out


@router.post("/strategy/parse")
async def parse_file(body: FileIn, _: User = Depends(admin)):
    """Check an uploaded YAML or JSON configuration file (whole, or just the settings to change) WITHOUT
    saving it. Returns the full validated configuration (to load into the editor and review), the changes
    against the active one, and warnings for settings that will be ignored."""
    try:
        data = yaml.safe_load(body.text)   # YAML is a superset of JSON, so .json files parse here too
    except yaml.YAMLError as e:
        raise HTTPException(400, f"not valid YAML/JSON: {str(e).splitlines()[0]}")
    if not isinstance(data, dict):
        raise HTTPException(400, "the file must contain a configuration mapping (weights:, thresholds:, risk: ...)")
    data.pop("_version_id", None)
    _, cur = await active_config(SessionLocal)
    # a file may hold only some sections or settings: they are laid over the active configuration
    merged = _merge(cur.model_dump(mode="json"), data)
    merged["version"] = cur.version          # versions are assigned on save, never taken from a file
    try:
        cfg = StrategyConfig.model_validate(merged)
    except ValidationError as e:
        raise HTTPException(400, "; ".join(f"{'.'.join(map(str, x['loc']))}: {x['msg']}" for x in e.errors()))
    clean = cfg.model_dump(mode="json")
    unknown = _unknown_keys(data, clean)
    return {"config": clean, "changes": diff(cur.model_dump(mode="json"), clean),
            "warnings": [f"unknown setting ignored: {k}" for k in unknown]}
