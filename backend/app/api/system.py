from fastapi import APIRouter, Depends

from app.api.deps import require_role
from app.core.config import get_settings
from app.db.models import Role

router = APIRouter(prefix="/api", tags=["system"])


@router.get("/health")
async def health():
    s = get_settings()
    return {"status": "ok", "env": s.app_env, "live_trading_enabled": s.live_trading_enabled}


@router.get("/admin/ping", dependencies=[Depends(require_role(Role.admin))])
async def admin_ping():
    return {"ok": True}
