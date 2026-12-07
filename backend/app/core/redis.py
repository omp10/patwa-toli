from redis.asyncio import Redis

from app.core.config import get_settings

_client: Redis | None = None


def connect(url: str | None = None, **kw) -> Redis:
    """Every Redis client is made here. redis-py 8 defaults to a 5 s socket timeout, which breaks
    blocking reads (BLPOP, pub/sub listens): reads wait indefinitely, connects still time out, and
    idle connections are health-checked so a dead server is noticed."""
    return Redis.from_url(url or get_settings().redis_url, socket_timeout=None, socket_connect_timeout=5,
                          health_check_interval=30, **kw)


def get_redis() -> Redis:
    global _client
    if _client is None:
        _client = connect(decode_responses=True)
    return _client
