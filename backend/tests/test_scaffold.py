import os


import pytest  # noqa: E402
from httpx import ASGITransport, AsyncClient  # noqa: E402

from app.main import app  # noqa: E402
from app.db.init_db import init_db  # noqa: E402
from app.strategy.config import load_strategy_config  # noqa: E402


@pytest.fixture
async def client(fresh_db):
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://t") as c:
        yield c


def test_strategy_config_loads_and_weights_total_100():
    cfg = load_strategy_config()
    assert sum(cfg.weights.model_dump().values()) == 100
    assert cfg.thresholds.a_plus == 85


async def test_health_reports_live_trading_disabled(client):
    r = await client.get("/api/health")
    assert r.status_code == 200
    assert r.json()["live_trading_enabled"] is False


async def test_login_and_role_guard(client):
    r = await client.post("/api/auth/login", data={"username": "admin@test.local", "password": "test-pass"})
    assert r.status_code == 200
    h = {"Authorization": f"Bearer {r.json()['access_token']}"}
    assert (await client.get("/api/auth/me", headers=h)).json()["role"] == "admin"
    assert (await client.get("/api/admin/ping", headers=h)).status_code == 200
    assert (await client.get("/api/config/strategy")).status_code == 401
    bad = await client.post("/api/auth/login", data={"username": "admin@test.local", "password": "nope"})
    assert bad.status_code == 401
