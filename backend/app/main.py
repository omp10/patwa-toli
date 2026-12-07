from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api import (alerts, analysis, auth, backtest, config, decision, greeks, indicators, market, notify,
                     performance, reports, system, trading, users)
from app.core.config import get_settings, production_problems
from app.db.init_db import init_db


@asynccontextmanager
async def lifespan(app: FastAPI):
    problems = production_problems(get_settings())
    if problems:
        raise RuntimeError("refusing to start in production: " + "; ".join(problems))
    await init_db()
    yield


app = FastAPI(title="PATWA TOLI A+ ULTRA", version="0.1.0", lifespan=lifespan)
app.add_middleware(CORSMiddleware,
                   allow_origins=[o.strip() for o in get_settings().cors_origins.split(",") if o.strip()],
                   allow_credentials=True, allow_methods=["*"], allow_headers=["*"])
app.include_router(system.router)
app.include_router(auth.router)
app.include_router(market.router)
app.include_router(indicators.router)
app.include_router(greeks.router)
app.include_router(analysis.router)
app.include_router(decision.router)
app.include_router(trading.router)
app.include_router(performance.router)
app.include_router(config.router)
app.include_router(users.router)
app.include_router(alerts.router)
app.include_router(backtest.router)
app.include_router(reports.router)
app.include_router(notify.router)
