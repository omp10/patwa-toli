"""Telegram / email notification settings, test sends and the delivery log (SOW 20)."""
from datetime import date

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from redis.asyncio import Redis
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.alerts.service import LEVELS, TYPES
from app.api.deps import current_user, require_role
from app.core.redis import get_redis
from app.db.models import AppSetting, AuditLog, NotificationDelivery, Role, User
from app.db.session import SessionLocal, get_db
from app.notify.channels import Message
from app.notify.service import PREFS_KEY, Notifier, merge_prefs

router = APIRouter(prefix="/api/notifications", tags=["notifications"], dependencies=[Depends(current_user)])
admin = require_role(Role.admin)


class ChannelPrefs(BaseModel):
    enabled: bool | None = None
    min_level: str | None = Field(None, pattern="^(info|warning|critical)$")
    types: list[str] | None = None
    all_types: bool = False      # true resets `types` to "every enabled alert type"


class DailyPrefs(BaseModel):
    enabled: bool | None = None
    time: str | None = Field(None, pattern=r"^([01]\d|2[0-3]):[0-5]\d$")
    channels: list[str] | None = None


class PrefsIn(BaseModel):
    telegram: ChannelPrefs | None = None
    email: ChannelPrefs | None = None
    daily_report: DailyPrefs | None = None
    watchdog: dict | None = None


async def _state(db: AsyncSession, r: Redis) -> dict:
    row = await db.get(AppSetting, PREFS_KEY)
    n = Notifier(r, SessionLocal)
    return {"prefs": merge_prefs(row.value if row else None), "channels": n.status(),
            "levels": list(LEVELS), "types": [{"type": k, "label": v[0], "level": v[1]} for k, v in TYPES.items()]}


@router.get("")
async def get_settings(db: AsyncSession = Depends(get_db), r: Redis = Depends(get_redis)):
    return await _state(db, r)


@router.put("")
async def put_settings(body: PrefsIn, user: User = Depends(admin), db: AsyncSession = Depends(get_db),
                       r: Redis = Depends(get_redis)):
    row = await db.get(AppSetting, PREFS_KEY)
    old = merge_prefs(row.value if row else None)
    new = merge_prefs(old)
    for ch in ("telegram", "email"):
        v: ChannelPrefs | None = getattr(body, ch)
        if v is None:
            continue
        if v.types is not None:
            bad = set(v.types) - set(TYPES)
            if bad:
                raise HTTPException(400, f"unknown alert types: {', '.join(sorted(bad))}")
        upd = v.model_dump(exclude_none=True, exclude={"all_types"})
        if v.all_types:
            upd["types"] = None
        new[ch].update(upd)
    if body.daily_report:
        d = body.daily_report.model_dump(exclude_none=True)
        if set(d.get("channels", [])) - {"telegram", "email"}:
            raise HTTPException(400, "daily report channels must be telegram and/or email")
        new["daily_report"].update(d)
    if body.watchdog is not None:
        new["watchdog"].update({"enabled": bool(body.watchdog.get("enabled", True))})
    if row:
        row.value, row.updated_by = new, user.id
    else:
        db.add(AppSetting(key=PREFS_KEY, value=new, updated_by=user.id))
    db.add(AuditLog(user_id=user.id, action="notification_prefs_changed", detail={"old": old, "new": new}))
    await db.commit()
    return await _state(db, r)


class TestIn(BaseModel):
    channel: str = Field(pattern="^(telegram|email)$")


@router.post("/test")
async def test_send(body: TestIn, user: User = Depends(admin), r: Redis = Depends(get_redis),
                    db: AsyncSession = Depends(get_db)):
    n = Notifier(r, SessionLocal, retries=1)
    if not n.channels[body.channel].configured:
        raise HTTPException(400, f"{body.channel} is not configured: set its values in .env and restart")
    res = await n.send(Message("Test notification", f"Test message requested by {user.email}."), "test",
                       [body.channel])
    db.add(AuditLog(user_id=user.id, action="notification_test", detail={"channel": body.channel, "result": res}))
    await db.commit()
    ok = res.get(body.channel, [])
    return {"sent": sum(ok), "failed": len(ok) - sum(ok)}


@router.post("/daily-report")
async def send_daily(day: date | None = None, user: User = Depends(admin), r: Redis = Depends(get_redis),
                     db: AsyncSession = Depends(get_db)):
    n = Notifier(r, SessionLocal, retries=1)
    if not any(c.configured for c in n.channels.values()):
        raise HTTPException(400, "no notification channel is configured")
    res = await n.daily_report(day)
    db.add(AuditLog(user_id=user.id, action="daily_report_sent", detail={"day": str(day or "today"), "result": res}))
    await db.commit()
    return {k: {"sent": sum(v), "failed": len(v) - sum(v)} for k, v in res.items()}


@router.get("/deliveries")
async def deliveries(limit: int = Query(100, le=500), status: str | None = None, db: AsyncSession = Depends(get_db)):
    q = select(NotificationDelivery).order_by(NotificationDelivery.id.desc()).limit(limit)
    if status:
        q = q.where(NotificationDelivery.status == status)
    return [{"id": d.id, "ts": d.ts, "alert_id": d.alert_id, "kind": d.kind, "channel": d.channel,
             "recipient": d.recipient, "status": d.status, "attempts": d.attempts, "error": d.error}
            for d in (await db.execute(q)).scalars().all()]
