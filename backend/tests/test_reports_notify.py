"""Phase 9: the 14 reports and their exports, Telegram/email delivery, watchdog, daily report."""
import csv
import io
import json
from datetime import datetime, timedelta, timezone

import fakeredis.aioredis
import httpx
import pytest
from httpx import ASGITransport, AsyncClient

from app.alerts.service import TYPES, Alerts
from app.core.config import Settings
from app.core.redis import get_redis
from app.db.models import Decision, NotificationDelivery, PaperTrade, RiskEvent
from app.db.session import SessionLocal
from app.main import app
from app.notify.channels import Message, SendError, Telegram
from app.notify.service import Notifier, alert_message, merge_prefs, wanted
from app.reports import catalog, render

T0 = datetime(2026, 12, 3, 5, 0, tzinfo=timezone.utc)   # 10:30 IST


@pytest.fixture
async def client(fresh_db):
    fake = fakeredis.aioredis.FakeRedis()
    app.dependency_overrides[get_redis] = lambda: fake
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://t") as c:
        c.redis = fake
        yield c
    app.dependency_overrides.clear()


async def login(c) -> dict:
    r = await c.post("/api/auth/login", data={"username": "admin@test.local", "password": "test-pass"})
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


async def seed():
    async with SessionLocal() as s:
        for i, (cond, cls, ok) in enumerate([("BULLISH", "A_PLUS", True), ("BEARISH", "QUALIFIED", True),
                                             ("NEUTRAL", "WATCH", False), ("NO_TRADE", "NO_TRADE", False)]):
            s.add(Decision(id=f"d{i}", ts=T0 + timedelta(minutes=5 * i), timeframe="5m", trigger="close_5m",
                           condition=cond, direction={"BULLISH": "CALL", "BEARISH": "PUT"}.get(cond),
                           classification=cls, bullish_score=80 - 10 * i, bearish_score=20 + 10 * i,
                           score_difference=60 - 20 * i, contract_symbol="NIFTY08DEC2624000CE" if ok else None,
                           contract_score=75 if ok else None, entry_permitted=ok,
                           no_trade_reason=None if ok else "score gap too small",
                           detail={"required_confirmations": [] if ok else ["score gap: 10 < 15"],
                                   "flags": ["NO_TRADE: VIX spike"] if cond == "NO_TRADE" else [],
                                   "reasons": ["r"],
                                   "contract": {"moneyness": "ATM", "premium": 120.5, "suitability": 75, "passed": True,
                                                "failed": [], "quote": {"symbol": "NIFTY08DEC2624000CE",
                                                                        "strike": 24000, "bid": 120, "ask": 120.5,
                                                                        "delta": 0.52, "iv": 14.1, "volume": 90000,
                                                                        "oi": 500000}} if ok else None},
                           strategy_version="v1"))
        for i, (pnl, d) in enumerate([(1000, "CALL"), (-500, "PUT")]):
            s.add(PaperTrade(decision_id=f"d{i}", status="CLOSED", symbol=f"S{i}", token="1", side="CE", direction=d,
                             expiry="2026-12-08", strike=24000, lot_size=75, initial_qty=75, qty_open=0,
                             entry_price=100, entry_ts=T0 + timedelta(minutes=5 * i + 1),
                             exit_ts=T0 + timedelta(minutes=5 * i + 31), exit_price=110, initial_stop=75,
                             stop_loss=75, target1=137.5, target2=175, gross_pnl=pnl + 40, charges=40,
                             realized_pnl=pnl, exit_reason="target2" if pnl > 0 else "stop_loss",
                             state={}, sizing={}, strategy_version="v1"))
        s.add(RiskEvent(ts=T0, rule="max_positions", action="BLOCKED_ENTRY", detail="1 open (max 1)"))
        await s.commit()


async def test_every_report_builds_and_exports(fresh_db):
    await seed()
    r = fakeredis.aioredis.FakeRedis()
    p = {"date": "2026-12-03", "from": "2026-12-01", "to": "2026-12-05", "week_of": "2026-12-03", "month": "2026-12"}
    assert len(catalog.REPORTS) == 14
    for key in catalog.REPORTS:
        rep = await catalog.build(key, SessionLocal, r, p)
        assert rep.title and rep.to_dict()["tables"] is not None, key
        assert render.to_csv(rep).startswith(b"\xef\xbb\xbf")
        assert render.to_xlsx(rep)[:2] == b"PK"
        assert render.to_pdf(rep)[:5] == b"%PDF-"

    d = dict((await catalog.build("daily", SessionLocal, r, {"date": "2026-12-03"})).summary)
    assert d["Paper trades"] == 2 and d["Net P&L"] == 500 and d["Decisions"] == 4
    bull = await catalog.build("bullish", SessionLocal, r, p)
    assert dict(bull.summary)["Signals"] == 1 and bull.tables[0].rows[0][-1] == 1000
    nt = await catalog.build("no_trade", SessionLocal, r, p)
    t = {x.title: x for x in nt.tables}
    assert dict(nt.summary)["Decisions without entry"] == 2
    assert ["score gap", 2] in t["Missing confirmations"].rows and ["VIX", 1] in t["Market-condition blocks"].rows
    c = await catalog.build("contracts", SessionLocal, r, p)
    assert dict(c.summary)["Average suitability"] == 75 and c.tables[2].rows[0][8] == 0.5
    rk = await catalog.build("risk", SessionLocal, r, p)
    assert dict(rk.summary)["Entries blocked"] == 1
    calls = await catalog.build("strategy", SessionLocal, r, {**p, "direction": "CALL"})
    assert dict(calls.summary)["Paper trades"] == 1


def test_period_and_filename():
    assert catalog.period({"week_of": "2026-12-03"})[0].isoformat() == "2026-11-30"
    assert catalog.period({"month": "2026-12"})[1].isoformat() == "2026-12-31"
    with pytest.raises(ValueError):
        catalog.period({"from": "2026-12-05", "to": "2026-12-01"})
    rep = catalog.Report("daily", "Daily", "2026-12-03 to 2026-12-03")
    assert render.filename(rep, "pdf") == "patwa-toli-daily-2026-12-03-to-2026-12-03.pdf"


async def test_reports_api(client):
    await seed()
    h = await login(client)
    assert len((await client.get("/api/reports", headers=h)).json()) == 14
    j = (await client.get("/api/reports/weekly?week_of=2026-12-03", headers=h)).json()
    assert j["period"] == "2026-11-30 to 2026-12-06" and j["summary"][1]["value"] == 2
    r = await client.get("/api/reports/positions/export?format=csv&from=2026-12-01&to=2026-12-05", headers=h)
    assert r.status_code == 200 and "attachment" in r.headers["content-disposition"]
    rows = list(csv.reader(io.StringIO(r.content.decode("utf-8-sig"))))
    assert rows[0] == ["Open and Closed Position Report"]
    r = await client.get("/api/reports/monthly/export?format=xlsx&month=2026-12", headers=h)
    assert r.headers["content-type"].startswith("application/vnd.openxml")
    assert (await client.get("/api/reports/nope", headers=h)).status_code == 404
    assert (await client.get("/api/reports/risk?from=2026-12-09&to=2026-12-01", headers=h)).status_code == 400
    assert (await client.get("/api/reports/risk/export?format=doc", headers=h)).status_code == 422
    audit = (await client.get("/api/audit", headers=h)).json()
    assert any(a["action"] == "report_exported" for a in audit)


class FakeChannel:
    def __init__(self, name, fail=0, permanent=False):
        self.name, self.fail, self.permanent = name, fail, permanent
        self.recipients, self.sent = ["a@x.test"], []

    configured = True

    async def send(self, to, m):
        if self.fail:
            self.fail -= 1
            raise SendError("boom", permanent=self.permanent)
        self.sent.append((to, m))


def test_routing_prefs():
    p = merge_prefs({"email": {"min_level": "critical"}, "telegram": {"types": ["kill_switch"]}})
    assert p["daily_report"]["time"] == "15:45"
    assert wanted(p, "email", "kill_switch", "critical") and not wanted(p, "email", "target_hit", "warning")
    assert wanted(p, "telegram", "kill_switch", "info") and not wanted(p, "telegram", "target_hit", "info")
    assert "15" not in alert_message({"type": "kill_switch", "message": "x", "level": "critical"}).subject


async def test_delivery_retries_and_log(fresh_db):
    r = fakeredis.aioredis.FakeRedis()
    tg, em = FakeChannel("telegram", fail=1), FakeChannel("email", fail=5, permanent=True)
    n = Notifier(r, SessionLocal, Settings(), channels=[tg, em], backoff_s=0)
    out = await n.on_alert({"id": 7, "ts": T0.isoformat(), "type": "kill_switch", "level": "critical", "message": "x"})
    assert out == {"telegram": [True], "email": [False]}
    assert len(tg.sent) == 1 and em.fail == 4          # permanent failures are not retried
    async with SessionLocal() as s:
        rows = (await s.execute(NotificationDelivery.__table__.select())).all()
    by = {x.channel: x for x in rows}
    assert by["telegram"].attempts == 2 and by["telegram"].status == "sent" and by["telegram"].alert_id == 7
    assert by["email"].status == "failed" and by["email"].recipient == "a***@x.test"
    # info alerts do not go to email by default
    assert await n.on_alert({"id": 8, "ts": T0.isoformat(), "type": "target_hit", "level": "info", "message": "y"}) \
        == {"telegram": [True]}


async def test_telegram_channel_hides_token():
    calls = []

    def handler(req: httpx.Request):
        calls.append(req)
        if req.url.path.endswith("sendDocument"):
            return httpx.Response(429, json={"ok": False, "description": "Too Many", "parameters": {"retry_after": 3}})
        return httpx.Response(200, json={"ok": True})

    s = Settings(telegram_bot_token="123:SECRET", telegram_chat_ids="11, 22")
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as c:
        tg = Telegram(s, client=c)
        assert tg.configured and tg.recipients == ["11", "22"]
        await tg.send("11", Message("A.B", "x-y"))
        assert json.loads(calls[0].content)["text"] == "*A\\.B*\nx\\-y"
        from app.notify.channels import Attachment
        with pytest.raises(SendError) as e:
            await tg.send("11", Message("s", "t", [Attachment("r.pdf", b"%PDF", "application/pdf")]))
        assert e.value.retry_after == 3 and "SECRET" not in str(e.value)

    def boom(req):
        raise httpx.ConnectError("fail", request=req)
    async with httpx.AsyncClient(transport=httpx.MockTransport(boom)) as c:
        with pytest.raises(SendError) as e:
            await Telegram(s, client=c).send("11", Message("s", "t"))
        assert "SECRET" not in str(e.value)


async def test_watchdog_failure_and_recovery(fresh_db):
    r = fakeredis.aioredis.FakeRedis()
    now = datetime(2026, 12, 3, 6, 0, tzinfo=timezone.utc)   # 11:30 IST Thursday, market open
    n = Notifier(r, SessionLocal, Settings(), channels=[], clock=lambda: now)
    fresh = (now - timedelta(seconds=5)).isoformat()
    await r.set("md:health", json.dumps({"heartbeat_at": fresh}))
    await r.set("trader:state", json.dumps({"ts": fresh}))
    await r.set("analysis:latest", json.dumps({"ts": (now - timedelta(hours=1)).isoformat()}))
    import app.notify.service as ns
    real = ns.catalog.heartbeats

    async def hb(redis):
        out = await real(redis)
        return [(name, ts, (now - datetime.fromisoformat(ts)).total_seconds() if ts else None) for name, ts, _ in out]
    ns.catalog.heartbeats = hb
    try:
        assert await n.watchdog() == ["Analysis"]
        assert await n.watchdog() == ["Analysis"]           # still down: no second alert
        await r.set("analysis:latest", json.dumps({"ts": fresh}))
        assert await n.watchdog() == []
    finally:
        ns.catalog.heartbeats = real
    async with SessionLocal() as s:
        from app.db.models import Alert
        types = [a.type for a in (await s.execute(Alert.__table__.select().order_by(Alert.id))).all()]
    assert types == ["service_failure", "system_recovery"]


async def test_daily_report_and_throttle(fresh_db):
    await seed()
    r = fakeredis.aioredis.FakeRedis()
    tg = FakeChannel("telegram")
    n = Notifier(r, SessionLocal, Settings(), channels=[tg], clock=lambda: datetime(2026, 12, 3, 10, 30, tzinfo=timezone.utc))
    await n._maybe_daily()                                   # 16:00 IST > 15:45
    assert len(tg.sent) == 1 and tg.sent[0][1].attachments[0].content[:5] == b"%PDF-"
    assert "Net P&L: 500" in tg.sent[0][1].text
    await n._maybe_daily()
    assert len(tg.sent) == 1                                 # once per day
    a = Alerts(r, SessionLocal)
    assert await a.throttled("broker_api_failure", "x", key="k") and not await a.throttled("broker_api_failure", "x", key="k")
    assert {"max_positions", "service_failure", "system_recovery", "database_failure"} <= set(TYPES)


async def test_notifications_api(client):
    h = await login(client)
    s = (await client.get("/api/notifications", headers=h)).json()
    assert s["channels"]["telegram"]["configured"] is False and s["prefs"]["email"]["min_level"] == "warning"
    s = (await client.put("/api/notifications", headers=h, json={"email": {"min_level": "critical"},
                                                                    "daily_report": {"time": "16:05"}})).json()
    assert s["prefs"]["email"]["min_level"] == "critical" and s["prefs"]["daily_report"]["time"] == "16:05"
    assert (await client.put("/api/notifications", headers=h, json={"telegram": {"types": ["nope"]}})).status_code == 400
    assert (await client.put("/api/notifications", headers=h, json={"daily_report": {"time": "25:00"}})).status_code == 422
    assert (await client.post("/api/notifications/test", headers=h, json={"channel": "telegram"})).status_code == 400
    assert (await client.get("/api/notifications/deliveries", headers=h)).json() == []
