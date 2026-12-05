"""In-app alerts and per-type preferences (SOW 11.10)."""
from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.alerts.service import PREFS_KEY, TYPES, default_prefs
from app.api.deps import current_user, require_role
from app.db.models import Alert, AppSetting, AuditLog, Role, User
from app.db.session import get_db

router = APIRouter(prefix="/api/alerts", tags=["alerts"], dependencies=[Depends(current_user)])


@router.get("")
async def alerts(after_id: int = 0, limit: int = Query(50, le=500), type: str | None = None,
                 db: AsyncSession = Depends(get_db)):
    q = select(Alert).where(Alert.id > after_id).order_by(Alert.id.desc()).limit(limit)
    if type:
        q = q.where(Alert.type.in_(type.split(",")))
    return [{"id": a.id, "ts": a.ts, "type": a.type, "level": a.level, "message": a.message, "detail": a.detail}
            for a in (await db.execute(q)).scalars().all()]


@router.get("/prefs")
async def prefs(db: AsyncSession = Depends(get_db)):
    row = await db.get(AppSetting, PREFS_KEY)
    cur = {**default_prefs(), **(row.value if row else {})}
    return [{"type": k, "label": v[0], "level": v[1], "enabled": cur[k]} for k, v in TYPES.items()]


@router.put("/prefs")
async def set_prefs(body: dict[str, bool], user: User = Depends(require_role(Role.admin, Role.operator)),
                    db: AsyncSession = Depends(get_db)):
    unknown = set(body) - set(TYPES)
    if unknown:
        raise HTTPException(400, f"unknown alert types: {', '.join(sorted(unknown))}")
    row = await db.get(AppSetting, PREFS_KEY)
    old = {**default_prefs(), **(row.value if row else {})}
    new = {**old, **body}
    if row:
        row.value, row.updated_by = new, user.id
    else:
        db.add(AppSetting(key=PREFS_KEY, value=new, updated_by=user.id))
    db.add(AuditLog(user_id=user.id, action="alert_prefs_changed",
                    detail={"changes": {k: [old[k], v] for k, v in body.items() if old[k] != v}}))
    await db.commit()
    return await prefs(db)
