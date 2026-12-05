from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.security import OAuth2PasswordRequestForm
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import current_user
from app.core.security import create_access_token, hash_password, password_problem, verify_password
from app.db.models import AuditLog, User
from app.db.session import get_db

router = APIRouter(prefix="/api/auth", tags=["auth"])


@router.post("/login")
async def login(request: Request, form: OAuth2PasswordRequestForm = Depends(), db: AsyncSession = Depends(get_db)):
    user = (await db.execute(select(User).where(User.email == form.username))).scalar_one_or_none()
    ok = user is not None and user.is_active and verify_password(form.password, user.password_hash)
    db.add(AuditLog(user_id=user.id if user else None, action="login" if ok else "login_failed",
                    detail={"email": form.username, "ip": request.client.host if request.client else None,
                            "agent": request.headers.get("user-agent", "")[:200]}))
    if ok:
        user.last_login_at = datetime.now(timezone.utc)
    await db.commit()
    if not ok:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Bad credentials")
    return {"access_token": create_access_token(user.id, user.role.value, user.token_version or 0),
            "token_type": "bearer"}


@router.get("/me")
async def me(user: User = Depends(current_user)):
    return {"id": user.id, "email": user.email, "role": user.role.value, "last_login_at": user.last_login_at}


class PasswordChange(BaseModel):
    current_password: str
    new_password: str


@router.post("/change-password")
async def change_password(body: PasswordChange, user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    if not verify_password(body.current_password, user.password_hash):
        raise HTTPException(400, "Current password is wrong")
    if problem := password_problem(body.new_password):
        raise HTTPException(400, problem)
    user.password_hash = hash_password(body.new_password)
    user.token_version = (user.token_version or 0) + 1      # other sessions are signed out
    db.add(AuditLog(user_id=user.id, action="password_changed", detail={}))
    await db.commit()
    return {"access_token": create_access_token(user.id, user.role.value, user.token_version), "token_type": "bearer"}


@router.post("/logout-all")
async def logout_all(user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    user.token_version = (user.token_version or 0) + 1
    db.add(AuditLog(user_id=user.id, action="logout_all", detail={}))
    await db.commit()
    return {"ok": True}
