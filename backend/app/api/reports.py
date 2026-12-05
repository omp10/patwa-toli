"""Reports (SOW 19): view on screen as JSON or export as CSV, Excel or PDF."""
import asyncio

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import Response
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import current_user
from app.core.redis import get_redis
from app.db.models import AuditLog, User
from app.db.session import SessionLocal, get_db
from app.reports import catalog, render

router = APIRouter(prefix="/api/reports", tags=["reports"], dependencies=[Depends(current_user)])
PARAMS = {"date", "week_of", "month", "from", "to", "direction", "timeframe", "strategy_version", "run_id"}


@router.get("")
async def list_reports():
    return [{"key": k, "title": v[0], "period": v[1], "filters": v[2]} for k, v in catalog.REPORTS.items()]


async def _build(key: str, request: Request, r: Redis):
    if key not in catalog.REPORTS:
        raise HTTPException(404, "unknown report")
    params = {k: v for k, v in request.query_params.items() if k in PARAMS and v}
    try:
        return await catalog.build(key, SessionLocal, r, params)
    except ValueError as e:
        raise HTTPException(400, f"bad parameter: {e}") from None


@router.get("/{key}")
async def view(key: str, request: Request, r: Redis = Depends(get_redis)):
    return (await _build(key, request, r)).to_dict()


@router.get("/{key}/export")
async def export(key: str, request: Request, format: str = Query("pdf", pattern="^(csv|xlsx|pdf)$"),
                 user: User = Depends(current_user), r: Redis = Depends(get_redis),
                 db: AsyncSession = Depends(get_db)):
    rep = await _build(key, request, r)
    body = await asyncio.to_thread(render.RENDERERS[format], rep)   # PDF/Excel building is CPU work
    db.add(AuditLog(user_id=user.id, action="report_exported",
                    detail={"report": key, "format": format, "period": rep.period, "filters": rep.filters}))
    await db.commit()
    name = render.filename(rep, format)
    return Response(body, media_type=render.MEDIA[format],
                    headers={"Content-Disposition": f'attachment; filename="{name}"'})
