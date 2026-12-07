"""Phase 7 APIs: config versions, users and sessions, audit, alerts, performance."""
from datetime import datetime, timedelta, timezone

import fakeredis.aioredis
import pytest
import yaml
from httpx import ASGITransport, AsyncClient

from app.alerts.service import Alerts
from app.core.redis import get_redis
from app.db.models import PaperTrade
from app.db.session import SessionLocal
from app.main import app
from app.strategy.store import active_config, diff, restart_needed


@pytest.fixture
async def client(fresh_db):
    fake = fakeredis.aioredis.FakeRedis()
    app.dependency_overrides[get_redis] = lambda: fake
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://t") as c:
        c.redis = fake
        yield c
    app.dependency_overrides.clear()


async def login(c, email="admin@test.local", pw="test-pass") -> dict:
    r = await c.post("/api/auth/login", data={"username": email, "password": pw})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


def test_diff_and_restart_sections():
    d = diff({"risk": {"max_lots": 10}, "greeks": {"r": 1}}, {"risk": {"max_lots": 5}, "greeks": {"r": 2}})
    assert d == [{"path": "greeks.r", "old": 1, "new": 2}, {"path": "risk.max_lots", "old": 10, "new": 5}]
    assert restart_needed(d) == ["marketdata"]


async def test_config_edit_versions_audit_and_rollback(client):
    h = await login(client)
    cfg = (await client.get("/api/config/strategy", headers=h)).json()
    first_id = cfg["_version_id"]
    cfg["risk"]["max_lots"] = 5
    cfg["thresholds"]["a_plus"] = 88
    pv = (await client.post("/api/config/strategy/preview", headers=h, json={"config": cfg, "note": "test"})).json()
    assert {c["path"] for c in pv["changes"]} == {"risk.max_lots", "thresholds.a_plus"}

    sub = client.redis.pubsub()
    await sub.subscribe("config:changed")
    r = await client.put("/api/config/strategy", headers=h, json={"config": cfg, "note": "tighter"})
    assert r.status_code == 200, r.text
    assert r.json()["restart_required"] == [] and r.json()["version"].endswith(f"+{r.json()['id']}")
    msgs = [m async for m in _drain(sub)]
    assert msgs and b"config:changed" == msgs[-1]["channel"]

    _, active = await active_config(SessionLocal)
    assert active.risk.max_lots == 5           # workers reloading now get the edit
    again = await client.put("/api/config/strategy", headers=h, json={"config": cfg, "note": "same"})
    assert again.status_code == 400 and "no changes" in again.text
    cfg["weights"]["open_interest"] = 99          # weights must total 100
    assert (await client.put("/api/config/strategy", headers=h, json={"config": cfg, "note": "bad"})).status_code == 400

    rb = await client.post(f"/api/config/versions/{first_id}/rollback", headers=h)
    assert rb.status_code == 200 and {c["path"] for c in rb.json()["changes"]} == {"risk.max_lots", "thresholds.a_plus"}
    vs = (await client.get("/api/config/versions", headers=h)).json()
    assert [v["source"] for v in vs[:3]] == ["rollback", "admin", "yaml"]
    audit = (await client.get("/api/audit?action=config_change", headers=h)).json()
    assert len(audit) == 2 and audit[0]["email"] == "admin@test.local"



async def test_config_file_export_and_upload(client):
    h = await login(client)
    exp = await client.get("/api/config/strategy/export", headers=h)
    assert exp.status_code == 200 and "attachment" in exp.headers["content-disposition"]
    whole = yaml.safe_load(exp.text)
    assert whole["risk"]["target_rr"] == [1.0, 2.0]

    # the exported file, edited, round-trips: nothing is saved by parsing
    whole["risk"]["max_lots"] = 4
    r = await client.post("/api/config/strategy/parse", headers=h, json={"text": yaml.safe_dump(whole)})
    assert r.status_code == 200, r.text
    assert r.json()["changes"] == [{"path": "risk.max_lots", "old": 10, "new": 4}] and r.json()["warnings"] == []
    _, active = await active_config(SessionLocal)
    assert active.risk.max_lots == 10

    # a partial file changes only what it names; JSON works too; unknown settings are reported
    part = '{"risk": {"stop_mode": "atr", "atr_multiplier": 2.5, "colour": "red"}, "foo": 1}'
    r = await client.post("/api/config/strategy/parse", headers=h, json={"text": part, "filename": "p.json"})
    body = r.json()
    assert {c["path"] for c in body["changes"]} == {"risk.stop_mode", "risk.atr_multiplier"}
    assert body["config"]["weights"]["eps"] == 20
    assert sorted(body["warnings"]) == ["unknown setting ignored: foo", "unknown setting ignored: risk.colour"]
    # and the loaded config saves through the normal audited path
    saved = await client.put("/api/config/strategy", headers=h, json={"config": body["config"], "note": "from file"})
    assert saved.status_code == 200 and saved.json()["version"] != body["config"]["version"]

    for bad, why in (("risk: {atr_multiplier: 9}", "less than or equal to 5"), ("risk: [1, 2", "not valid YAML"),
                     ("- just a list", "configuration mapping"), ("timeframes: {active: 2h}", "unknown timeframes")):
        r = await client.post("/api/config/strategy/parse", headers=h, json={"text": bad})
        assert r.status_code == 400 and why in r.text, (bad, r.text)


async def _drain(sub):
    for _ in range(5):
        m = await sub.get_message(timeout=0.2)
        if m and m["type"] == "message":
            yield m


async def test_viewer_cannot_edit_or_manage(client):
    h = await login(client)
    r = await client.post("/api/users", headers=h, json={"email": "v@test.local", "password": "viewer-pass-1",
                                                          "role": "viewer"})
    assert r.status_code == 201
    vh = await login(client, "v@test.local", "viewer-pass-1")
    assert (await client.post("/api/config/strategy/parse", headers=vh, json={"text": "risk: {}"})).status_code == 403
    assert (await client.get("/api/config/strategy/export", headers=vh)).status_code == 200
    cfg = (await client.get("/api/config/strategy", headers=vh)).json()
    assert (await client.put("/api/config/strategy", headers=vh, json={"config": cfg, "note": "x"})).status_code == 403
    assert (await client.get("/api/users", headers=vh)).status_code == 403
    assert (await client.post("/api/trading/kill-switch", headers=vh,
                              json={"active": True, "reason": "nope"})).status_code == 403


async def test_user_lifecycle_and_session_revocation(client):
    h = await login(client)
    assert (await client.post("/api/users", headers=h, json={"email": "o@test.local", "password": "short",
                                                             "role": "operator"})).status_code == 400
    uid = (await client.post("/api/users", headers=h, json={"email": "o@test.local", "password": "operator-pass-1",
                                                            "role": "operator"})).json()["id"]
    oh = await login(client, "o@test.local", "operator-pass-1")
    assert (await client.get("/api/auth/me", headers=oh)).json()["role"] == "operator"

    await client.patch(f"/api/users/{uid}", headers=h, json={"role": "viewer"})
    assert (await client.get("/api/auth/me", headers=oh)).status_code == 401      # old token revoked
    oh = await login(client, "o@test.local", "operator-pass-1")
    assert (await client.get("/api/auth/me", headers=oh)).json()["role"] == "viewer"

    r = await client.post("/api/auth/change-password", headers=oh,
                          json={"current_password": "operator-pass-1", "new_password": "operator-pass-2"})
    assert r.status_code == 200
    assert (await client.get("/api/auth/me", headers=oh)).status_code == 401
    assert (await client.get("/api/auth/me",
                             headers={"Authorization": f"Bearer {r.json()['access_token']}"})).status_code == 200

    await client.patch(f"/api/users/{uid}", headers=h, json={"is_active": False})
    assert (await client.post("/api/auth/login", data={"username": "o@test.local",
                                                       "password": "operator-pass-2"})).status_code == 401
    me = (await client.get("/api/auth/me", headers=h)).json()
    assert (await client.patch(f"/api/users/{me['id']}", headers=h, json={"is_active": False})).status_code == 400
    logins = (await client.get("/api/audit?action=login,login_failed", headers=h)).json()
    assert {a["action"] for a in logins} == {"login", "login_failed"}


async def test_alerts_and_prefs(client):
    h = await login(client)
    a = Alerts(client.redis, SessionLocal, cache_s=0)
    assert await a.emit("stop_loss_hit", "Closed X (stop_loss)")
    assert not await a.emit("neutral", "Neutral market")          # off by default
    assert not await a.emit("not_a_type", "x")
    r = await client.put("/api/alerts/prefs", headers=h, json={"stop_loss_hit": False, "neutral": True})
    assert r.status_code == 200
    assert not await a.emit("stop_loss_hit", "again")
    assert await a.emit("neutral", "Neutral market")
    items = (await client.get("/api/alerts", headers=h)).json()
    assert [x["type"] for x in items] == ["neutral", "stop_loss_hit"] and items[1]["level"] == "warning"
    assert (await client.get(f"/api/alerts?after_id={items[0]['id']}", headers=h)).json() == []
    assert (await client.put("/api/alerts/prefs", headers=h, json={"bogus": True})).status_code == 400


async def test_performance_endpoint(client):
    h = await login(client)
    t0 = datetime(2026, 12, 3, 5, 0, tzinfo=timezone.utc)
    async with SessionLocal() as s:
        for i, (pnl, d) in enumerate([(1000, "CALL"), (-500, "PUT"), (700, "CALL")]):
            s.add(PaperTrade(status="CLOSED", symbol=f"S{i}", token="1", side="CE", direction=d,
                             expiry="2026-12-08", strike=24000, lot_size=75, initial_qty=75, qty_open=0,
                             entry_price=100, entry_ts=t0 + timedelta(hours=i),
                             exit_ts=t0 + timedelta(hours=i, minutes=30), exit_price=110, initial_stop=75,
                             stop_loss=75, target1=137.5, target2=175, gross_pnl=pnl + 40, charges=40,
                             realized_pnl=pnl, exit_reason="target2" if pnl > 0 else "stop_loss",
                             state={}, sizing={}, strategy_version="v1"))
        await s.commit()
    p = (await client.get("/api/performance", headers=h)).json()
    assert p["summary"]["trades"] == 3 and p["summary"]["net_pnl"] == 1200 and p["summary"]["win_rate"] == 66.7
    assert p["summary"]["avg_holding_minutes"] == 30 and p["summary"]["signals"] == 0
    calls = (await client.get("/api/performance?direction=CALL&from=2026-12-03&to=2026-12-03", headers=h)).json()
    assert calls["summary"]["trades"] == 2
    assert (await client.get("/api/performance?expiry=monthly", headers=h)).json()["summary"]["trades"] == 0
    f = (await client.get("/api/performance/filters", headers=h)).json()
    assert f["exit_reason"] and "v1" in f["strategy_version"]
