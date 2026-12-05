"""NSE session timing. Holidays are not yet modelled: add the NSE holiday list in Phase 1 follow-up."""
from datetime import datetime, time
from zoneinfo import ZoneInfo

IST = ZoneInfo("Asia/Kolkata")
OPEN, CLOSE = time(9, 15), time(15, 30)


def now_ist() -> datetime:
    return datetime.now(IST)


def is_market_open(t: datetime | None = None) -> bool:
    t = (t or now_ist()).astimezone(IST)
    return t.weekday() < 5 and OPEN <= t.time() < CLOSE
