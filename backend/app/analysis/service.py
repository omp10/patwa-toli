"""Analytical Engine worker (SOW 3.2): evaluates the ten parameters on every completed
candle of the active timeframe, and refreshes a display copy every 30 seconds."""
import asyncio
import json
import logging
from datetime import datetime

from redis.asyncio import Redis
from redis.exceptions import ResponseError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.analysis.engine import AnalysisResult, run
from app.analysis import snapshot
from app.analysis.loader import InputLoader
from app.candles.service import CLOSED_CHANNEL
from app.alerts.service import Alerts
from app.db.models import AnalysisRun, Decision as DecisionRow
from app.decision.engine import Decision, decide
from app.monitoring.latency import ms_since, record
from app.strategy.config import StrategyConfig
from app.strategy.store import CHANNEL as CONFIG_CHANNEL, active_config

log = logging.getLogger(__name__)
LATEST_KEY = "analysis:latest"
UPDATED_CHANNEL = "analysis:updated"
DECISION_KEY = "decision:latest"
# Confirmed (candle-close) decisions only. A stream, not Pub/Sub: entries wait for the trader if it is
# down or reconnecting, and stay pending until it acknowledges them.
DECISION_STREAM = "decision:stream"
DECISION_STREAM_MAXLEN = 500   # a backlog, not history (that is in Postgres); the server's Redis is capped at 96 MB
DECISION_GROUP = "trader"


async def ensure_decision_group(r: Redis) -> None:
    """Both the analysis worker and the trader call this at startup, so the group exists before the
    first decision is written, whichever worker starts first."""
    try:
        await r.xgroup_create(DECISION_STREAM, DECISION_GROUP, id="$", mkstream=True)
    except ResponseError as e:
        if "BUSYGROUP" not in str(e):
            raise


class AnalysisService:
    def __init__(self, redis: Redis, sessions: async_sessionmaker[AsyncSession], cfg: StrategyConfig,
                 refresh_seconds: int = 30):
        self.r, self.sessions, self.cfg = redis, sessions, cfg
        self.loader = InputLoader(redis, sessions, cfg)
        self.refresh_seconds = refresh_seconds
        self.config_version_id: int | None = None
        self.alerts = Alerts(redis, sessions)
        self.last_condition: str | None = None
        self.last_close: str | None = None   # bucket end of the last active-timeframe close evaluated

    async def ensure_config_version(self) -> int:
        """Use the active (database) configuration and remember its version id (SOW 14.5, 18)."""
        self.config_version_id, cfg = await active_config(self.sessions)
        if cfg != self.cfg:
            self.cfg = cfg
            self.loader = InputLoader(self.r, self.sessions, cfg)
        return self.config_version_id

    async def _config_watch(self) -> None:
        pubsub = self.r.pubsub()
        await pubsub.subscribe(CONFIG_CHANNEL)
        async for m in pubsub.listen():
            if m.get("type") == "message":
                await self.ensure_config_version()
                log.info("strategy config reloaded: %s", self.cfg.version)

    async def _alerts(self, dec: Decision) -> None:
        """Signal alerts on confirmed decisions (SOW 11.10)."""
        a, cond = self.alerts, dec.condition
        side = {"BULLISH": "CALL", "BEARISH": "PUT"}.get(cond)
        scores = f"bull {dec.bullish_score:.0f} / bear {dec.bearish_score:.0f}"
        info = {"classification": dec.classification, "bullish": dec.bullish_score, "bearish": dec.bearish_score,
                "contract": dec.contract["quote"]["symbol"] if dec.contract else None}
        if self.last_condition is not None and cond != self.last_condition:
            await a.emit("direction_change", f"Market condition {self.last_condition} -> {cond} ({scores})", **info)
        self.last_condition = cond
        if side and dec.classification == "A_PLUS":
            await a.emit("new_a_plus", f"A+ {cond.lower()} setup ({scores})", **info)
        if side and dec.classification == "QUALIFIED":
            await a.emit("qualified_setup", f"Qualified {cond.lower()} setup ({scores})", **info)
        if side and dec.classification in self.cfg.decision.entry_classes and not dec.contract_ok:
            failed = set((dec.contract or {}).get("failed", []))
            text = " ".join(dec.required_confirmations).lower()
            if "liquidity" in failed or "spread" in failed or "depth" in failed or "liquid" in text:
                await a.emit("contract_liquidity", f"{side} setup but no liquid contract: "
                                                   f"{', '.join(sorted(failed)) or 'see decision'}", **info)
            if "expiry" in failed or "expiry" in text:
                await a.emit("expiry_restriction", f"{side} setup blocked by the expiry-day rule", **info)
        if side and dec.classification in self.cfg.decision.entry_classes:
            await a.emit(f"buy_{side.lower()}", f"BUY {side} signal: {info['contract'] or 'no contract'} "
                                                f"({dec.classification}, {scores})", **info)
        if dec.entry_permitted:
            await a.emit("entry_confirmed", f"Entry confirmed on candle close: BUY {side} {info['contract']}", **info)
        elif cond == "NEUTRAL":
            await a.emit("neutral", f"Neutral market ({scores})", **info)
        elif cond == "NO_TRADE":
            await a.emit("no_trade", f"NO TRADE: {dec.no_trade_reason or 'conditions not met'}", **info)

    async def evaluate(self, trigger: str, persist: bool,
                       candle_close_at: str | None = None) -> tuple[AnalysisResult, Decision]:
        x = await self.loader.load(self.cfg.timeframes.active)
        res = run(x, self.cfg)
        payload = {**res.to_dict(), "trigger": trigger}
        dec = decide(payload, self.cfg, trigger)
        dec_payload = json.dumps(dec.to_dict(), default=str)
        await self.r.set(LATEST_KEY, json.dumps(payload, default=str))
        await self.r.set(DECISION_KEY, dec_payload)
        await self.r.publish(UPDATED_CHANNEL, json.dumps({"ts": payload["ts"], "trigger": trigger}))
        if persist:
            if self.config_version_id is None:
                await self.ensure_config_version()
            d = res.to_dict()
            async with self.sessions() as s:
                run_row = AnalysisRun(ts=res.ts, timeframe=res.timeframe, trigger=trigger, readings=d["readings"],
                                      selections=d["selections"], flags=d["flags"], summary=d["summary"],
                                      strategy_version=self.cfg.version,
                                      inputs=json.loads(json.dumps(snapshot.dump(x), default=str)),
                                      config_version_id=self.config_version_id)
                s.add(run_row)
                await s.flush()
                row = DecisionRow(
                    ts=dec.ts, timeframe=dec.timeframe, trigger=trigger, condition=dec.condition,
                    direction=dec.direction, classification=dec.classification,
                    bullish_score=dec.bullish_score, bearish_score=dec.bearish_score,
                    score_difference=dec.score_difference,
                    contract_symbol=dec.contract["quote"]["symbol"] if dec.contract else None,
                    contract_score=dec.contract_score, entry_permitted=dec.entry_permitted,
                    no_trade_reason=dec.no_trade_reason, detail=json.loads(dec_payload),
                    analysis_run_id=run_row.id, config_version_id=self.config_version_id,
                    strategy_version=self.cfg.version)
                s.add(row)
                await s.commit()
            await self.r.xadd(DECISION_STREAM, {"d": json.dumps({**json.loads(dec_payload), "id": row.id,
                                                                 "candle_close_at": candle_close_at})},
                              maxlen=DECISION_STREAM_MAXLEN, approximate=True)
            if candle_close_at:
                await record(self.r, "decision", ms_since(datetime.fromisoformat(candle_close_at)))
            await self._alerts(dec)
        return res, dec

    def close_to_evaluate(self, msg: dict) -> str | None:
        """The active-timeframe candle close this message announces, or None if there is nothing new to run.

        The index and the future close the same candle a few milliseconds apart and each close is
        announced separately, so "10m" appears in two messages per candle. Only the NIFTY index close
        (the one carrying ``closed_at``) counts, and each candle is evaluated once: running twice
        saved two decisions and sent every alert twice.
        """
        closed_at = (msg.get("closed_at") or {}).get(self.cfg.timeframes.active)
        if not closed_at or closed_at == self.last_close:
            return None
        self.last_close = closed_at
        return closed_at

    async def _on_candles(self) -> None:
        pubsub = self.r.pubsub()
        await pubsub.subscribe(CLOSED_CHANNEL)
        async for m in pubsub.listen():
            if m.get("type") != "message":
                continue
            try:
                if closed_at := self.close_to_evaluate(json.loads(m["data"])):
                    await self.evaluate(f"close_{self.cfg.timeframes.active}", persist=True,
                                        candle_close_at=closed_at)
            except Exception as e:  # noqa: BLE001
                log.exception("analysis on candle close failed")
                await self.alerts.system_error("analysis on candle close", e)

    async def _refresh(self) -> None:
        while True:
            try:
                await self.evaluate("refresh", persist=False)
            except Exception:  # noqa: BLE001
                log.exception("analysis refresh failed")
            await asyncio.sleep(self.refresh_seconds)

    async def run(self) -> None:
        await self.ensure_config_version()
        await ensure_decision_group(self.r)
        await asyncio.gather(self._on_candles(), self._refresh(), self._config_watch())
