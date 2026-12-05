"""Strategy configuration (SOW 18): view, edit (admin), version history, diff, rollback."""
from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from redis.asyncio import Redis
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import current_user, require_role
from app.core.redis import get_redis
from app.db.models import ConfigVersion, Role, User
from app.db.session import SessionLocal, get_db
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
