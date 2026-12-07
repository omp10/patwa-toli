"""Production guards: secrets check and the uptime-monitor endpoint."""
import json
from datetime import datetime, timedelta, timezone

import fakeredis.aioredis
import pytest
from httpx import ASGITransport, AsyncClient

from app.core.config import Settings, production_problems
from app.core.redis import get_redis
from app.main import app


def test_production_problems():
    dev = Settings(app_env="development")
    assert production_problems(dev) == []
    bad = Settings(app_env="paper", jwt_secret="change-me", bootstrap_admin_password="short",
                   database_url="postgresql+asyncpg://patwa:patwa_dev@db:5432/patwa")
    assert len(production_problems(bad)) == 3
    good = Settings(app_env="paper", jwt_secret="x" * 40, bootstrap_admin_password="a-long-password-1",
                    database_url="postgresql+asyncpg://patwa:S3cure-pass@db:5432/patwa")
    assert production_problems(good) == []
    assert production_problems(Settings(app_env="paper", jwt_secret="y" * 40, bootstrap_admin_password=None,
                                        database_url="postgresql+asyncpg://u:p@db/x")) == []


@pytest.fixture
async def client(fresh_db):
    fake = fakeredis.aioredis.FakeRedis()
    app.dependency_overrides[get_redis] = lambda: fake
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://t") as c:
        c.redis = fake
        yield c
    app.dependency_overrides.clear()


async def test_ready_endpoint(client):
    r = await client.get("/api/health/ready")
    assert r.status_code == 503
    assert r.json()["checks"] == {"database": True, "redis": True, "market_data": False, "trader": False}
    now = datetime.now(timezone.utc)
    await client.redis.set("md:health", json.dumps({"heartbeat_at": now.isoformat()}))
    await client.redis.set("trader:state", json.dumps({"ts": (now - timedelta(seconds=5)).isoformat()}))
    r = await client.get("/api/health/ready")
    assert r.status_code == 200 and r.json()["status"] == "ok"
    await client.redis.set("trader:state", json.dumps({"ts": (now - timedelta(minutes=5)).isoformat()}))
    assert (await client.get("/api/health/ready")).json()["checks"]["trader"] is False
