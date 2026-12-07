"""Connection and delay monitoring (client request: "delay tracking").

Every stage measures from a point in market time, so the numbers add up along the pipeline:
  feed      exchange tick time        -> tick received by the market-data worker
  candle    candle close (bucket end) -> indicators published by the candle worker
  decision  candle close              -> decision published by the analysis worker
  order     candle close              -> paper entry filled by the trader

Workers push samples to short Redis lists (newest first); the API summarises them.
The feed stage is sampled in-process (hundreds of ticks a second) and written with the health record.
"""
import json
from collections import deque
from dataclasses import asdict, dataclass
from datetime import datetime, timezone

from redis.asyncio import Redis

LAT_KEY = "lat:{}"
KEEP = 500
STAGES = {
    "feed": "Exchange tick → received",
    "candle": "Candle close → indicators ready",
    "decision": "Candle close → decision published",
    "order": "Candle close → paper order filled",
}
# above these the stage is shown as slow (ms, p95)
WARN_MS = {"feed": 2000, "candle": 4000, "decision": 8000, "order": 10000}


def ms_since(t: datetime, now: datetime | None = None) -> float:
    now = now or datetime.now(timezone.utc)
    t = t if t.tzinfo else t.replace(tzinfo=timezone.utc)
    return round((now - t).total_seconds() * 1000, 1)


def summarize(samples: list[float]) -> dict | None:
    if not samples:
        return None
    s = sorted(samples)
    pick = lambda q: s[min(len(s) - 1, int(q * len(s)))]  # noqa: E731
    return {"n": len(s), "p50": pick(0.5), "p95": pick(0.95), "max": s[-1], "last": samples[-1]}


class Rolling:
    """In-process window of the latest samples (oldest first)."""

    def __init__(self, n: int = KEEP):
        self.buf: deque[float] = deque(maxlen=n)

    def add(self, ms: float) -> None:
        self.buf.append(ms)

    def summary(self) -> dict | None:
        return summarize(list(self.buf))


@dataclass
class ConnectionStats:
    """Broker stream state, kept by the adapter and published with market-data health."""
    connected: bool = False
    connects: int = 0
    disconnects: int = 0
    last_connected_at: str | None = None
    last_disconnected_at: str | None = None
    last_error: str | None = None

    def up(self) -> None:
        self.connected, self.connects = True, self.connects + 1
        self.last_connected_at = datetime.now(timezone.utc).isoformat()

    def down(self, error: str) -> None:
        if self.connected:
            self.disconnects += 1
        self.connected = False
        self.last_disconnected_at = datetime.now(timezone.utc).isoformat()
        self.last_error = error[:200]

    @property
    def reconnects(self) -> int:
        return max(self.connects - 1, 0)

    def to_dict(self) -> dict:
        return {**asdict(self), "reconnects": self.reconnects}


async def record(r: Redis, stage: str, ms: float, at: datetime | None = None) -> None:
    item = json.dumps({"ms": ms, "at": (at or datetime.now(timezone.utc)).isoformat()})
    pipe = r.pipeline()
    pipe.lpush(LAT_KEY.format(stage), item)
    pipe.ltrim(LAT_KEY.format(stage), 0, KEEP - 1)
    await pipe.execute()


async def read_stage(r: Redis, stage: str) -> dict | None:
    raw = await r.lrange(LAT_KEY.format(stage), 0, KEEP - 1)
    items = [json.loads(x) for x in raw]
    if not items:
        return None
    out = summarize([i["ms"] for i in reversed(items)])
    out["last_at"] = items[0]["at"]
    return out
