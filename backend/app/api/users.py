"""User management and activity logs (SOW 15). Administrator only."""
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import require_role
from app.core.security import hash_password, password_problem
from app.db.models import AuditLog, Role, User
from app.db.session import get_db

admin = require_role(Role.admin)
router = APIRouter(prefix="/api", tags=["users"])


def _user(u: User) -> dict:
    return {"id": u.id, "email": u.email, "role": u.role.value, "is_active": u.is_active,
            "created_at": u.created_at, "last_login_at": u.last_login_at}


async def _audit(db: AsyncSession, by: User, action: str, **detail) -> None:
    db.add(AuditLog(user_id=by.id, action=action, detail=detail))


@router.get("/users")
async def list_users(_: User = Depends(admin), db: AsyncSession = Depends(get_db)):
    return [_user(u) for u in (await db.execute(select(User).order_by(User.created_at))).scalars().all()]


class UserIn(BaseModel):
    email: str = Field(pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$", max_length=255)
    password: str
    role: Role = Role.viewer

    @field_validator("email")
    @classmethod
    def lower(cls, v: str) -> str:
        return v.strip().lower()


@router.post("/users", status_code=201)
async def create_user(body: UserIn, me: User = Depends(admin), db: AsyncSession = Depends(get_db)):
    if problem := password_problem(body.password):
        raise HTTPException(400, problem)
    if (await db.execute(select(User).where(User.email == body.email))).scalar_one_or_none():
        raise HTTPException(409, "A user with this email exists")
    u = User(email=body.email, password_hash=hash_password(body.password), role=body.role)
    db.add(u)
    await db.flush()
    await _audit(db, me, "user_created", target=u.id, email=u.email, role=u.role.value)
    await db.commit()
    return _user(u)


class UserPatch(BaseModel):
    role: Role | None = None
    is_active: bool | None = None


@router.patch("/users/{user_id}")
async def update_user(user_id: str, body: UserPatch, me: User = Depends(admin), db: AsyncSession = Depends(get_db)):
    u = await db.get(User, user_id)
    if not u:
        raise HTTPException(404, "User not found")
    if u.id == me.id and (body.is_active is False or (body.role and body.role != Role.admin)):
        raise HTTPException(400, "You cannot deactivate or demote yourself")
    changes = {}
    if body.role is not None and body.role != u.role:
        changes["role"] = [u.role.value, body.role.value]
        u.role = body.role
    if body.is_active is not None and body.is_active != u.is_active:
        changes["is_active"] = [u.is_active, body.is_active]
        u.is_active = body.is_active
    if changes:
        u.token_version = (u.token_version or 0) + 1        # role or access changed: sign out everywhere
        await _audit(db, me, "user_updated", target=u.id, email=u.email, changes=changes)
        await db.commit()
    return _user(u)


class PasswordReset(BaseModel):
    new_password: str


@router.post("/users/{user_id}/reset-password")
async def reset_password(user_id: str, body: PasswordReset, me: User = Depends(admin),
                         db: AsyncSession = Depends(get_db)):
    u = await db.get(User, user_id)
    if not u:
        raise HTTPException(404, "User not found")
    if problem := password_problem(body.new_password):
        raise HTTPException(400, problem)
    u.password_hash = hash_password(body.new_password)
    u.token_version = (u.token_version or 0) + 1
    await _audit(db, me, "password_reset", target=u.id, email=u.email)
    await db.commit()
    return {"ok": True}


@router.post("/users/{user_id}/revoke-sessions")
async def revoke_sessions(user_id: str, me: User = Depends(admin), db: AsyncSession = Depends(get_db)):
    u = await db.get(User, user_id)
    if not u:
        raise HTTPException(404, "User not found")
    u.token_version = (u.token_version or 0) + 1
    await _audit(db, me, "sessions_revoked", target=u.id, email=u.email)
    await db.commit()
    return {"ok": True}


@router.get("/audit")
async def audit(_: User = Depends(admin), db: AsyncSession = Depends(get_db), action: str | None = None,
                user_id: str | None = None, since: datetime | None = None, limit: int = Query(100, le=1000)):
    """User activity and login history (SOW 15, 14.4)."""
    q = select(AuditLog, User.email).outerjoin(User, User.id == AuditLog.user_id) \
        .order_by(AuditLog.id.desc()).limit(limit)
    if action:
        q = q.where(AuditLog.action.in_(action.split(",")))
    if user_id:
        q = q.where(AuditLog.user_id == user_id)
    if since:
        q = q.where(AuditLog.ts >= since)
    return [{"id": a.id, "ts": a.ts, "user_id": a.user_id, "email": email, "action": a.action, "detail": a.detail}
            for a, email in (await db.execute(q)).all()]
