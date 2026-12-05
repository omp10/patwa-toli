import json
import math
from datetime import date, datetime
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field, model_validator
from redis.asyncio import Redis

from app.api.deps import current_user
from app.core.redis import get_redis
from app.greeks.chain import years_to_expiry
from app.greeks.model import expected_move, greeks, implied_vol, theta_cost
from app.marketdata.clock import now_ist
from app.marketdata.store import CHAIN_META_KEY
from app.db.session import SessionLocal
from app.strategy.store import active_config

router = APIRouter(prefix="/api/greeks", tags=["greeks"], dependencies=[Depends(current_user)])


@router.get("/meta")
async def meta(r: Redis = Depends(get_redis)):
    """Forward, ATM IV, time to expiry and broker comparison for the latest chain snapshot."""
    raw = await r.get(CHAIN_META_KEY)
    return json.loads(raw) if raw else None


class CalcIn(BaseModel):
    side: Literal["CE", "PE"]
    spot: float = Field(gt=0)
    strike: float = Field(gt=0)
    expiry: date
    forward: float | None = Field(default=None, gt=0)
    iv_pct: float | None = Field(default=None, gt=0, lt=500)
    premium: float | None = Field(default=None, gt=0)
    holding_minutes: float = Field(default=30, gt=0)
    at: datetime | None = None

    @model_validator(mode="after")
    def one_of(self):
        if (self.iv_pct is None) == (self.premium is None):
            raise ValueError("give exactly one of iv_pct or premium")
        return self


@router.post("/calc")
async def calc(x: CalcIn):
    """What-if calculator: Greeks from an IV, or IV + Greeks from a premium."""
    r = (await active_config(SessionLocal))[1].greeks.risk_free_rate
    T = years_to_expiry(x.expiry, x.at or now_ist())
    b = math.log(x.forward / x.spot) / T if x.forward else None
    sigma = x.iv_pct / 100 if x.iv_pct else implied_vol(x.side, x.premium, x.spot, x.strike, T, r, b)
    if sigma is None:
        raise HTTPException(422, "premium is outside no-arbitrage bounds; IV undefined")
    g = greeks(x.side, x.spot, x.strike, T, r, sigma, b)
    return {
        "t_years": T, "iv_pct": sigma * 100, "price": g.price, "delta": g.delta, "gamma": g.gamma,
        "theta_per_day": g.theta, "vega_per_pt": g.vega,
        "expected_move_pts": expected_move(x.spot, sigma, x.holding_minutes),
        "theta_cost_over_holding": theta_cost(g, x.holding_minutes),
    }
