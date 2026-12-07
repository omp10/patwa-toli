"""Entry point: python -m app.workers.candles"""
import asyncio
import logging

from app.candles.builder import TIMEFRAMES, warmup_days
from app.candles.service import CandleService
from app.core.config import get_settings
from app.core.redis import connect
from app.db.init_db import init_db
from app.db.session import SessionLocal
from app.strategy.store import active_config


async def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    s = get_settings()
    await init_db()
    _, cfg = await active_config(SessionLocal)
    params = cfg.indicators.params()
    # replay enough 1m history for the longest timeframe, but never more than the market-data worker stored
    need = max(warmup_days(tf, params.bars_needed()) for tf in TIMEFRAMES)
    svc = CandleService(connect(s.redis_url), SessionLocal, params,
                        active_tf=cfg.timeframes.active, higher_tf=cfg.timeframes.higher,
                        warmup_days=s.backfill_days, index_warmup_days=min(need, s.index_backfill_days))
    await svc.run()


if __name__ == "__main__":
    asyncio.run(main())
