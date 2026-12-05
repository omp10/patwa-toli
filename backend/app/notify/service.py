"""Notifier (SOW 20): delivers alerts from the `alerts` channel to Telegram and email, watches the other
services' heartbeats and the database, and sends the end-of-day report. Every delivery attempt is logged."""
import asyncio
import json
import logging
from datetime import date, datetime, timezone

from redis.asyncio import Redis
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.alerts.service import CHANNEL, LEVELS, TYPES, Alerts
from app.core.config import Settings, get_settings
from app.db.models import AppSetting, NotificationDelivery
from app.marketdata.clock import IST, is_market_open
from app.notify.channels import Attachment, Email, Message, SendError, Telegram
from app.reports import catalog, render

log = logging.getLogger(__name__)
PREFS_KEY = "notify_prefs"
DAILY_SENT_KEY = "notify:daily_report_sent"

DEFAULT_PREFS = {
    "telegram": {"enabled": True, "min_level": "info", "types": None},     # None = every enabled alert type
    "email": {"enabled": True, "min_level": "warning", "types": None},
    "daily_report": {"enabled": True, "time": "15:45", "channels": ["email", "telegram"]},
    "watchdog": {"enabled": True},
}
# service -> (seconds without an update before it counts as down, only while the market is open)
WATCH = {"Market data": (60, False), "Trader": (60, False), "Analysis": (15 * 60, True)}


def merge_prefs(stored: dict | None) -> dict:
    out = json.loads(json.dumps(DEFAULT_PREFS))
    for k, v in (stored or {}).items():
        if k in out and isinstance(v, dict):
            out[k].update(v)
    return out


def wanted(prefs: dict, channel: str, type_: str, level: str) -> bool:
    p = prefs.get(channel) or {}
    if not p.get("enabled"):
        return False
    if p.get("types") is not None and type_ not in p["types"]:
        return False
    return LEVELS.get(level, 0) >= LEVELS.get(p.get("min_level", "info"), 0)


def alert_message(a: dict) -> Message:
    label = TYPES.get(a["type"], (a["type"],))[0]
    ts = datetime.fromisoformat(a["ts"]).astimezone(IST) if a.get("ts") else datetime.now(IST)
    icon = {"critical": "[CRITICAL]", "warning": "[WARNING]"}.get(a.get("level"), "")
    return Message(f"{icon} {label}".strip(), f"{a['message']}\n{ts:%d %b %Y %H:%M:%S} IST")


class Notifier:
    def __init__(self, redis: Redis, sessions: async_sessionmaker[AsyncSession], settings: Settings | None = None,
                 channels: list | None = None, retries: int = 3, backoff_s: float = 2.0, clock=None):
        s = settings or get_settings()
        self.r, self.sessions = redis, sessions
        self.channels = {c.name: c for c in (channels if channels is not None else [Telegram(s), Email(s)])}
        self.retries, self.backoff_s = retries, backoff_s
        self.clock = clock or (lambda: datetime.now(timezone.utc))
        self.alerts = Alerts(redis, sessions)
        self.down: set[str] = set()

    async def prefs(self) -> dict:
        async with self.sessions() as s:
            row = await s.get(AppSetting, PREFS_KEY)
        return merge_prefs(row.value if row else None)

    def status(self) -> dict:
        return {n: {"configured": c.configured, "recipients": len(c.recipients)} for n, c in self.channels.items()}

    # ---- delivery ------------------------------------------------------------
    async def _deliver(self, channel: str, to: str, m: Message, kind: str, alert_id: int | None) -> bool:
        c = self.channels[channel]
        err, n = None, 0
        for n in range(1, self.retries + 1):
            try:
                await c.send(to, m)
                err = None
                break
            except SendError as e:
                err = str(e)
                if e.permanent or n == self.retries:
                    break
                await asyncio.sleep(e.retry_after or self.backoff_s * 2 ** (n - 1))
            except Exception as e:  # noqa: BLE001
                err = f"{type(e).__name__}: {e}"[:300]
                break
        await self._log(alert_id, kind, channel, to, "failed" if err else "sent", n, err)
        if err:
            log.warning("%s delivery to %s failed: %s", channel, _mask(to), err)
        return err is None

    async def _log(self, alert_id, kind, channel, to, status, attempts, error) -> None:
        try:
            async with self.sessions() as s:
                s.add(NotificationDelivery(alert_id=alert_id, kind=kind, channel=channel, recipient=_mask(to),
                                           status=status, attempts=attempts, error=error))
                await s.commit()
        except Exception:  # noqa: BLE001 - the database may be the thing that is down
            log.exception("could not log delivery")

    async def send(self, m: Message, kind: str, channels: list[str], alert_id: int | None = None) -> dict:
        """Sends to every recipient of each configured channel; returns {channel: [ok, ...]}."""
        out = {}
        jobs = []
        for name in channels:
            c = self.channels.get(name)
            if not c or not c.configured:
                continue
            for to in c.recipients:
                jobs.append((name, self._deliver(name, to, m, kind, alert_id)))
        results = await asyncio.gather(*(j for _, j in jobs))
        for (name, _), ok in zip(jobs, results):
            out.setdefault(name, []).append(ok)
        return out

    async def on_alert(self, a: dict, prefs: dict | None = None) -> dict:
        prefs = prefs or await self.prefs()
        chans = [n for n in self.channels if wanted(prefs, n, a["type"], a.get("level", "info"))]
        if not chans:
            return {}
        return await self.send(alert_message(a), a["type"], chans, a.get("id"))

    async def _listen(self) -> None:
        pubsub = self.r.pubsub()
        await pubsub.subscribe(CHANNEL)
        prefs, loaded = await self.prefs(), self.clock()
        async for m in pubsub.listen():
            if m.get("type") != "message":
                continue
            try:
                if (self.clock() - loaded).total_seconds() > 15:
                    loaded = self.clock()
                    try:
                        prefs = await self.prefs()
                    except Exception:  # noqa: BLE001 - keep the last prefs while the database is down
                        log.warning("could not reload notification prefs")
                # deliver in the background so a slow SMTP server never delays the next alert
                asyncio.create_task(self.on_alert(json.loads(m["data"]), prefs))
            except Exception:  # noqa: BLE001
                log.exception("alert delivery failed")

    # ---- watchdog ------------------------------------------------------------
    async def check_database(self) -> bool:
        try:
            async with self.sessions() as s:
                await s.execute(text("SELECT 1"))
            return True
        except Exception as e:  # noqa: BLE001
            log.warning("database check failed: %s", e)
            return False

    async def watchdog(self) -> list[str]:
        """Emits service_failure / database_failure once when something goes down and system_recovery when it
        comes back. Returns the services currently considered down."""
        now_down: set[str] = set()
        db_ok = await self.check_database()
        if not db_ok:
            now_down.add("Database")
        market_open = is_market_open(self.clock())
        for name, ts, age in await catalog.heartbeats(self.r):
            if name not in WATCH:
                continue
            limit, only_open = WATCH[name]
            if only_open and not market_open:
                continue
            if ts is None or age is None or age > limit:
                now_down.add(name)
        for name in sorted(now_down - self.down):
            if name == "Database":
                # the alert row cannot be stored, so deliver it straight to the channels
                a = {"id": None, "ts": self.clock().isoformat(), "type": "database_failure", "level": "critical",
                     "message": "Database unreachable: trading state cannot be saved"}
                await self.r.publish(CHANNEL, json.dumps(a))
            else:
                await self.alerts.emit("service_failure", f"{name} service has stopped updating", service=name)
        for name in sorted(self.down - now_down):
            await self.alerts.emit("system_recovery", f"{name} is healthy again", service=name)
        self.down = now_down
        return sorted(now_down)

    # ---- end-of-day report -------------------------------------------------------
    async def daily_report(self, day: date | None = None, channels: list[str] | None = None) -> dict:
        day = day or self.clock().astimezone(IST).date()
        rep = await catalog.build("daily", self.sessions, self.r, {"date": day.isoformat()})
        summary = dict(rep.summary)
        lines = [f"{k}: {summary.get(k)}" for k in ("Decisions", "Paper trades", "Winning", "Losing", "Win rate %",
                                                     "Net P&L", "Charges", "Max drawdown")]
        m = Message(f"Daily report {day:%d %b %Y}", "\n".join(lines),
                    [Attachment(render.filename(rep, "pdf"), render.to_pdf(rep), "application/pdf")])
        prefs = await self.prefs()
        out = await self.send(m, "daily_report", channels or prefs["daily_report"]["channels"])
        if any(all(v) for v in out.values()):
            await self.alerts.emit("daily_report", f"Daily report for {day:%d %b} sent via {', '.join(out)}")
        return out

    async def _maybe_daily(self) -> None:
        prefs = (await self.prefs())["daily_report"]
        now = self.clock().astimezone(IST)
        if not prefs.get("enabled") or now.weekday() >= 5:
            return
        hh, mm = map(int, str(prefs.get("time", "15:45")).split(":"))
        if (now.hour, now.minute) < (hh, mm):
            return
        if await self.r.get(DAILY_SENT_KEY) == now.date().isoformat().encode():
            return
        await self.r.set(DAILY_SENT_KEY, now.date().isoformat())
        await self.daily_report(now.date())

    async def _periodic(self) -> None:
        while True:
            try:
                if (await self.prefs())["watchdog"].get("enabled", True):
                    await self.watchdog()
            except Exception:  # noqa: BLE001
                log.exception("watchdog failed")
                if not await self.check_database():
                    self.down.add("Database")
            try:
                await self._maybe_daily()
            except Exception as e:  # noqa: BLE001
                log.exception("daily report failed")
                await self.alerts.system_error("daily report", e)
            await asyncio.sleep(30)

    async def run(self) -> None:
        log.info("notifier channels: %s", self.status())
        await asyncio.gather(self._listen(), self._periodic())


def _mask(to: str) -> str:
    """Recipients are logged partly hidden: enough to tell them apart, not to harvest them."""
    if "@" in to:
        user, _, dom = to.partition("@")
        return f"{user[:2]}***@{dom}"
    return f"{to[:3]}***{to[-2:]}" if len(to) > 5 else "***"
