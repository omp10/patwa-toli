"""Parse Angel One's public scrip master into normalized Instruments."""
import json
import logging
from datetime import date, datetime
from pathlib import Path

import httpx

from app.brokers.base import Instrument

log = logging.getLogger(__name__)

SCRIP_MASTER_URL = "https://margincalculator.angelone.in/OpenAPI_File/files/OpenAPIScripMaster.json"
NIFTY_INDEX_TOKEN = "99926000"
INDIA_VIX_TOKEN = "99926017"


def _expiry(s: str) -> date | None:
    s = (s or "").strip()
    if not s:
        return None
    return datetime.strptime(s.title(), "%d%b%Y").date()


def parse_row(row: dict, constituents: set[str]) -> Instrument | None:
    """Keep only what this platform needs: NIFTY index, India VIX, NIFTY F&O, NIFTY 50 equities."""
    exch, itype, name, token = row.get("exch_seg"), row.get("instrumenttype", ""), row.get("name", ""), row.get("token")
    tick = float(row.get("tick_size") or 0) / 100 or 0.05  # master stores tick size in paise
    lot = int(float(row.get("lotsize") or 1))
    symbol = row.get("symbol", "")

    if exch == "NSE" and token in (NIFTY_INDEX_TOKEN, INDIA_VIX_TOKEN):
        nm = "NIFTY" if token == NIFTY_INDEX_TOKEN else "INDIA VIX"
        return Instrument(token, symbol, nm, "NSE", "INDEX", None, None, 1, 0.05 if nm == "NIFTY" else 0.0025)
    if exch == "NFO" and name == "NIFTY":
        if itype == "FUTIDX":
            return Instrument(token, symbol, name, "NFO", "FUT", _expiry(row["expiry"]), None, lot, tick)
        if itype == "OPTIDX" and symbol[-2:] in ("CE", "PE"):
            strike = float(row["strike"]) / 100  # master stores strike * 100
            return Instrument(token, symbol, name, "NFO", symbol[-2:], _expiry(row["expiry"]), strike, lot, tick)
    if exch == "NSE" and symbol.endswith("-EQ") and name in constituents:
        return Instrument(token, symbol, name, "NSE", "EQ", None, None, 1, tick)
    return None


def parse_master(rows: list[dict], constituents: set[str]) -> list[Instrument]:
    out = [i for r in rows if (i := parse_row(r, constituents))]
    missing = constituents - {i.name for i in out if i.kind == "EQ"}
    if missing:
        log.warning("scrip master: constituents not found: %s", sorted(missing))
    return out


async def fetch_master(cache_dir: Path, today: date) -> list[dict]:
    """Download once per day (file is tens of MB) and cache it."""
    cache_dir.mkdir(parents=True, exist_ok=True)
    path = cache_dir / f"angel_scrip_master_{today:%Y%m%d}.json"
    if not path.exists():
        log.info("downloading Angel One scrip master")
        async with httpx.AsyncClient(timeout=120) as c:
            r = await c.get(SCRIP_MASTER_URL)
            r.raise_for_status()
            path.write_bytes(r.content)
        for old in cache_dir.glob("angel_scrip_master_*.json"):
            if old != path:
                old.unlink(missing_ok=True)
    return json.loads(path.read_bytes())
