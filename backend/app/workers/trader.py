"""Entry point: python -m app.workers.trader (paper trading only; never places broker orders)."""
import asyncio
import logging

from redis.asyncio import Redis

from app.core.config import get_settings
from app.db.init_db import init_db
from app.db.session import SessionLocal
from app.strategy.store import active_config
from app.trading.service import TraderService


async def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    await init_db()
    _, cfg = await active_config(SessionLocal)
    await TraderService(Redis.from_url(get_settings().redis_url), SessionLocal, cfg).run()


if __name__ == "__main__":
    asyncio.run(main())
