"""Entry point: python -m app.workers.backtest"""
import asyncio
import logging


from app.backtest.service import worker
from app.core.config import get_settings
from app.core.redis import connect
from app.db.init_db import init_db
from app.db.session import SessionLocal


async def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    await init_db()
    await worker(connect(get_settings().redis_url), SessionLocal)


if __name__ == "__main__":
    asyncio.run(main())
