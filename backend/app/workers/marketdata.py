"""Entry point: python -m app.workers.marketdata"""
import asyncio
import logging


from app.brokers.registry import make_adapter
from app.core.config import get_settings
from app.core.redis import connect
from app.db.init_db import init_db
from app.db.session import SessionLocal
from app.marketdata.service import MarketDataService
from app.marketdata.store import MarketStore
from app.marketdata.validator import DataValidator
from app.strategy.store import active_config


async def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    s = get_settings()
    await init_db()
    g = (await active_config(SessionLocal))[1].greeks
    svc = MarketDataService(
        make_adapter(s), MarketStore(connect(s.redis_url), SessionLocal),
        DataValidator(stale_after_s=s.stale_after_seconds),
        strikes_each_side=s.strikes_each_side, chain_every_s=s.chain_snapshot_seconds,
        backfill_days=s.backfill_days, index_backfill_days=s.index_backfill_days,
        greeks_params=g.params(), greeks_source=g.source, greeks_warn_iv_pts=g.disagreement_warn_iv_pts,
        **({"market_open": lambda: True} if s.broker == "mock" else {}),
    )
    await svc.run()


if __name__ == "__main__":
    asyncio.run(main())
