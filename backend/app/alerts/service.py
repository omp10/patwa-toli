"""In-app alerts (SOW 11.10). Every worker emits through here: the alert is stored, published on the
`alerts` channel (Phase 9 delivers it to Telegram/email), and can be switched off per type."""
import json
import logging
import time
from datetime import datetime, timezone

from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.db.models import Alert, AppSetting

log = logging.getLogger(__name__)
CHANNEL = "alerts"
PREFS_KEY = "alert_prefs"

# type -> (label, level, enabled by default)
TYPES: dict[str, tuple[str, str, bool]] = {
    "new_a_plus": ("New A+ setup", "info", True),
    "buy_call": ("BUY CALL signal", "info", True),
    "buy_put": ("BUY PUT signal", "info", True),
    "direction_change": ("Market direction change", "info", True),
    "neutral": ("Neutral market condition", "info", False),     # every candle: noisy, off by default
    "no_trade": ("NO TRADE condition", "info", False),
    "entry_confirmed": ("Entry confirmation", "info", True),
    "entry_blocked": ("Entry blocked by risk rules", "warning", True),
    "order_executed": ("Simulated order execution", "info", True),
    "order_rejected": ("Simulated order rejected", "warning", True),
    "stop_loss_hit": ("Stop-loss hit", "warning", True),
    "target_hit": ("Target hit", "info", True),
    "trailing_activated": ("Trailing stop-loss activation", "info", True),
    "daily_loss_limit": ("Daily loss limit", "critical", True),
    "loss_cooldown": ("Consecutive-loss cooldown", "warning", True),
    "kill_switch": ("Kill switch", "critical", True),
    "data_disconnected": ("Market-data disconnection", "critical", True),
    "data_restored": ("Market data restored", "info", True),
    "system_error": ("System errors", "critical", True),
    # SOW 20 additions (Phase 9)
    "qualified_setup": ("Qualified setup", "info", True),
    "position_closed": ("Position closed", "info", True),
    "trailing_updated": ("Trailing stop-loss updated", "info", False),   # every tick it ratchets: off by default
    "max_positions": ("Maximum positions reached", "warning", True),
    "duplicate_blocked": ("Duplicate trade blocked", "warning", True),
    "insufficient_capital": ("Insufficient capital", "warning", True),
    "contract_liquidity": ("Contract liquidity failure", "warning", True),
    "expiry_restriction": ("Expiry-day restriction", "warning", True),
    "broker_api_failure": ("Broker API failure", "critical", True),
    "data_delay": ("Market-data delay", "warning", True),
    "websocket_disconnected": ("WebSocket disconnection", "critical", True),
    "database_failure": ("Database failure", "critical", True),
    "service_failure": ("Service failure", "critical", True),
    "system_recovery": ("System recovery", "info", True),
    "daily_report": ("Daily report sent", "info", True),
}
LEVELS = {"info": 0, "warning": 1, "critical": 2}


def default_prefs() -> dict[str, bool]:
    return {k: v[2] for k, v in TYPES.items()}


class Alerts:
    def __init__(self, redis: Redis, sessions: async_sessionmaker[AsyncSession], cache_s: float = 10):
        self.r, self.sessions, self.cache_s = redis, sessions, cache_s
        self._prefs: dict[str, bool] | None = None
        self._loaded = 0.0
        self._last_error = 0.0
        self._last: dict[str, float] = {}

    async def prefs(self) -> dict[str, bool]:
        if self._prefs is None or time.monotonic() - self._loaded > self.cache_s:
            async with self.sessions() as s:
                row = await s.get(AppSetting, PREFS_KEY)
            self._prefs = {**default_prefs(), **(row.value if row else {})}
            self._loaded = time.monotonic()
        return self._prefs

    async def emit(self, type_: str, message: str, level: str | None = None, **detail) -> bool:
        """Never raises: an alert failure must not break trading logic."""
        try:
            if type_ not in TYPES or not (await self.prefs()).get(type_, True):
                return False
            level = level or TYPES[type_][1]
            now = datetime.now(timezone.utc)
            detail = json.loads(json.dumps(detail, default=str))
            async with self.sessions() as s:
                row = Alert(ts=now, type=type_, level=level, message=message[:500], detail=detail)
                s.add(row)
                await s.commit()
                aid = row.id
            await self.r.publish(CHANNEL, json.dumps({"id": aid, "ts": now.isoformat(), "type": type_,
                                                      "level": level, "message": message, "detail": detail}))
            return True
        except Exception:  # noqa: BLE001
            log.exception("alert %s failed", type_)
            return False

    async def throttled(self, type_: str, message: str, key: str | None = None, every_s: float = 300,
                        **detail) -> bool:
        """Emits at most once per `every_s` for the same type+key (failures that repeat every loop)."""
        k = f"{type_}:{key}"
        if time.monotonic() - self._last.get(k, -1e9) < every_s:
            return False
        self._last[k] = time.monotonic()
        return await self.emit(type_, message, **detail)

    async def system_error(self, where: str, exc: BaseException, every_s: float = 60) -> None:
        """Rate-limited so a failing loop does not flood the alert list."""
        if time.monotonic() - self._last_error >= every_s:
            self._last_error = time.monotonic()
            await self.emit("system_error", f"{where}: {type(exc).__name__}: {exc}"[:300], where=where)
