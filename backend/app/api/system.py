import json
from datetime import datetime, timezone

from fastapi import APIRouter, Depends
from fastapi.responses import JSONResponse
from redis.asyncio import Redis
from sqlalchemy import text

from app.api.deps import current_user, require_role
from app.core.config import get_settings
from app.core.redis import get_redis
from app.db.models import Role
from app.db.session import SessionLocal
from app.marketdata.store import HEALTH_KEY
from app.monitoring.latency import STAGES, WARN_MS, read_stage

router = APIRouter(prefix="/api", tags=["system"])


@router.get("/health")
async def health():
    s = get_settings()
    return {"status": "ok", "env": s.app_env, "live_trading_enabled": s.live_trading_enabled}


# heartbeat key -> (field, seconds without an update before the check fails)
READY_HEARTBEATS = {"market_data": ("md:health", "heartbeat_at", 60), "trader": ("trader:state", "ts", 60)}


@router.get("/health/ready")
async def ready(r: Redis = Depends(get_redis)):
    """For an external uptime monitor: 200 when the database, Redis, market data and the trader are all
    alive, 503 otherwise. Names what failed and nothing else (no auth needed)."""
    checks: dict[str, bool] = {}
    try:
        async with SessionLocal() as s:
            await s.execute(text("SELECT 1"))
        checks["database"] = True
    except Exception:  # noqa: BLE001
        checks["database"] = False
    try:
        checks["redis"] = bool(await r.ping())
    except Exception:  # noqa: BLE001
        checks["redis"] = False
    now = datetime.now(timezone.utc)
    for name, (key, field, limit) in READY_HEARTBEATS.items():
        ok = False
        if checks["redis"]:
            try:
                ts = (json.loads(await r.get(key) or "{}") or {}).get(field)
                if ts:
                    t = datetime.fromisoformat(str(ts))
                    ok = (now - (t if t.tzinfo else t.replace(tzinfo=timezone.utc))).total_seconds() <= limit
            except (ValueError, TypeError):
                ok = False
        checks[name] = ok
    good = all(checks.values())
    return JSONResponse({"status": "ok" if good else "degraded", "checks": checks}, status_code=200 if good else 503)


@router.get("/admin/ping", dependencies=[Depends(require_role(Role.admin))])
async def admin_ping():
    return {"ok": True}


@router.get("/system/latency", dependencies=[Depends(current_user)])
async def latency(r: Redis = Depends(get_redis)):
    """Broker connection and pipeline delays: tick -> candle -> decision -> paper order (ms, recent window)."""
    health = json.loads(await r.get(HEALTH_KEY) or "null") or {}
    stages = {"feed": health.get("feed_latency_ms")}
    for st in ("candle", "decision", "order"):
        stages[st] = await read_stage(r, st)
    now = datetime.now(timezone.utc)
    last_tick = health.get("last_tick_at")
    age = None
    if last_tick:
        t = datetime.fromisoformat(str(last_tick))
        age = round((now - (t if t.tzinfo else t.replace(tzinfo=timezone.utc))).total_seconds(), 1)
    return {
        "broker": health.get("broker"),
        "market_open": health.get("market_open"),
        "worker_running": bool(health),
        "connection": health.get("connection"),
        "last_tick_at": last_tick,
        "last_tick_age_s": age,
        "heartbeat_at": health.get("heartbeat_at"),
        "stages": [{"stage": k, "label": STAGES[k], "warn_ms": WARN_MS[k], **(v or {"n": 0})}
                   for k, v in stages.items()],
    }
