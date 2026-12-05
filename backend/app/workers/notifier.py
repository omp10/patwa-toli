"""Entry point: python -m app.workers.notifier (Telegram/email delivery, watchdog, end-of-day report)."""
import asyncio
import logging

from redis.asyncio import Redis

from app.core.config import get_settings
from app.db.init_db import init_db
from app.db.session import SessionLocal
from app.notify.service import Notifier


async def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)   # its request log line would contain the bot token
    await init_db()
    await Notifier(Redis.from_url(get_settings().redis_url), SessionLocal).run()


if __name__ == "__main__":
    asyncio.run(main())
