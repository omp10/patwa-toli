"""Market Data Engine (SOW 3.1, 4): bootstrap -> backfill -> stream + chain snapshots + health."""
import asyncio
import logging
from collections.abc import Callable
from datetime import date, datetime, timedelta, timezone

from dataclasses import asdict

from app.monitoring.latency import Rolling, ms_since
from app.brokers.base import Instrument, MarketDataAdapter, OptionGreeks, Tick
from app.greeks.chain import GreeksParams, compare, enrich_chain
from app.marketdata import clock
from app.marketdata.store import ATM_IV_KEY, CHAIN_META_KEY, PINNED_KEY, MarketStore, dumps
from app.marketdata.universe import Universe, build_universe, needs_rebuild
from app.alerts.service import Alerts
from app.marketdata.validator import DataValidator, Issue, check_candles, entries_blocked

log = logging.getLogger(__name__)


class MarketDataService:
    def __init__(self, adapter: MarketDataAdapter, store: MarketStore, validator: DataValidator, *,
                 strikes_each_side: int = 10, chain_every_s: int = 30, backfill_days: int = 5,
                 index_backfill_days: int | None = None,
                 market_open: Callable[[], bool] = clock.is_market_open,
                 greeks_params: GreeksParams = GreeksParams(), greeks_source: str = "local",
                 greeks_warn_iv_pts: float = 2.0):
        self.adapter, self.store, self.validator = adapter, store, validator
        self.strikes_each_side = strikes_each_side
        self.chain_every_s = chain_every_s
        self.backfill_days = backfill_days
        self.index_backfill_days = max(index_backfill_days or backfill_days, backfill_days)
        self.market_open = market_open
        self.greeks_params = greeks_params
        self.greeks_source = greeks_source
        self.greeks_warn_iv_pts = greeks_warn_iv_pts
        self.by_token: dict[str, Instrument] = {}
        self.universe: Universe | None = None
        self.spot: float | None = None
        self.last_tick_at: datetime | None = None
        self.feed_delay = Rolling()
        self.oi_base: dict[str, int] = {}
        self._oi_day: date | None = None
        self._active_issue_keys: set[tuple] = set()
        self.alerts = Alerts(store.r, store.sessions)
        self._was_blocked: bool | None = None
        self.pinned: list[Instrument] = []        # held contracts outside the ATM window
        self._resubscribe = False

    # ---- setup ---------------------------------------------------------------
    async def bootstrap(self) -> None:
        await self.adapter.connect()
        insts = await self.adapter.instruments()
        self.by_token = {i.token: i for i in insts}
        index = next(i for i in insts if i.kind == "INDEX" and i.name == "NIFTY")
        [tick] = await self.adapter.snapshot([index])
        self.spot = tick.ltp
        await self.rebuild_universe()
        log.info("bootstrap: %d instruments, spot %.2f", len(insts), self.spot)

    async def rebuild_universe(self) -> None:
        assert self.spot is not None
        today = clock.now_ist().date()
        self.universe = u = build_universe(list(self.by_token.values()), self.spot, today, self.strikes_each_side)
        await self.store.put_universe({
            "broker": self.adapter.name, "atm": u.atm, "strike_step": u.strike_step, "expiry": u.expiry,
            "expiries": u.expiries[:6],
            "index": {"token": u.index.token, "symbol": u.index.symbol},
            "vix": {"token": u.vix.token, "symbol": u.vix.symbol} if u.vix else None,
            "future": {"token": u.future.token, "symbol": u.future.symbol, "lot_size": u.future.lot_size,
                       "expiry": u.future.expiry} if u.future else None,
            "options": [{"token": i.token, "symbol": i.symbol, "strike": i.strike, "side": i.kind,
                         "lot_size": i.lot_size, "tick_size": i.tick_size} for i in u.options],
            "stocks": [{"token": i.token, "symbol": i.symbol, "name": i.name} for i in u.stocks],
        })
        log.info("universe: ATM %.0f, expiry %s, %d options, %d stocks", u.atm, u.expiry, len(u.options), len(u.stocks))

    async def backfill(self) -> None:
        """Historical 1m candles for index, future, VIX and stocks (SOW 4.1, 12.1)."""
        u = self.universe
        assert u is not None
        end = datetime.now(timezone.utc)
        index_like = [i for i in (u.index, u.future, u.vix) if i]
        for inst in index_like + u.stocks:
            # the index, future and VIX get a longer history so the 1h / 4h trend EMAs are warm at the open
            days = self.index_backfill_days if inst in index_like else self.backfill_days
            start = end - timedelta(days=days)
            try:
                bars = await self.adapter.history(inst, "1m", start, end)
            except Exception as e:  # noqa: BLE001 - one bad symbol must not stop the rest
                await self._raise([Issue("missing", "warning", inst.token, f"history failed: {e}")])
                continue
            await self.store.save_candles(inst, "1m", bars, self.adapter.name)
            await self._raise(check_candles(bars, timedelta(minutes=1), inst.token))
        log.info("backfill done")

    # ---- live ----------------------------------------------------------------
    async def on_tick(self, t: Tick) -> None:
        inst = self.by_token.get(t.token)
        ok, issues = self.validator.check_tick(t, inst)
        await self._raise(issues)
        if not ok:
            return
        self.last_tick_at = datetime.now(timezone.utc)
        if self.market_open():   # off-hours snapshots carry old exchange times and are not delays
            self.feed_delay.add(ms_since(t.ts, self.last_tick_at))
        await self.store.put_tick(t, inst)
        if self.universe and t.token == self.universe.index.token:
            self.spot = t.ltp

    async def snapshot_chain(self) -> int:
        """Full option-chain snapshot via REST (OI, depth, Greeks) every N seconds (SOW 4.3)."""
        u = self.universe
        if not u or not u.options:
            return 0
        ticks = await self.adapter.snapshot(u.options)
        broker_greeks: dict[tuple[float, str], OptionGreeks] = {}
        try:
            broker_greeks = {(g.strike, g.side): g for g in await self.adapter.option_greeks("NIFTY", u.expiry)
                             if g.expiry == u.expiry}
        except NotImplementedError:
            pass
        except Exception as e:  # noqa: BLE001
            await self._raise([Issue("missing", "warning", None, f"broker option greeks unavailable: {e}")])

        today = clock.now_ist().date()
        if self._oi_day != today:
            self.oi_base, self._oi_day = {}, today
        pairs = []
        for t in ticks:
            inst = self.by_token.get(t.token)
            if not inst:
                continue
            if t.oi is not None:
                # Baseline = first OI seen today. TODO: use previous session close OI once stored.
                self.oi_base.setdefault(t.token, t.oi)
            pairs.append((inst, t))
            await self.on_tick(t)
        greeks, gsrc = await self._greeks(pairs, broker_greeks)
        missing = {i.token for i in u.options} - {t.token for t in ticks}
        if missing:
            await self._raise([Issue("missing", "warning", None, f"{len(missing)} option quotes missing")])
        return await self.store.save_chain(datetime.now(timezone.utc), pairs, greeks, self.oi_base, gsrc)

    async def _greeks(self, pairs, broker_greeks):
        """Local Greeks for every contract; broker values used only if configured (SOW 13.4)."""
        if not self.spot:
            return {}, {}
        local, meta = enrich_chain(pairs, self.spot, clock.now_ist(), self.greeks_params)
        chosen, src = dict(local), {k: "local" for k in local}
        if self.greeks_source == "broker":
            chosen.update(broker_greeks)
            src.update({k: "broker" for k in broker_greeks})
        diff = compare(local, broker_greeks)
        if diff.get("n") and diff["iv_pts"] > self.greeks_warn_iv_pts:
            await self._raise([Issue("greeks_disagree", "warning", None,
                                     f"local vs broker IV differ by {diff['iv_pts']:.1f} pts (median)")])
        if meta:
            if meta.failed > len(pairs) // 2:
                await self._raise([Issue("greeks_failed", "warning", None,
                                         f"IV could not be solved for {meta.failed}/{len(pairs)} contracts")])
            await self.store.r.set(CHAIN_META_KEY, dumps({**asdict(meta), "broker_compare": diff,
                                                         "source": self.greeks_source}))
            if meta.atm_iv is not None:
                pipe = self.store.r.pipeline()
                pipe.lpush(ATM_IV_KEY, dumps({"ts": meta.ts, "iv": meta.atm_iv, "expiry": meta.expiry}))
                pipe.ltrim(ATM_IV_KEY, 0, 999)
                await pipe.execute()
        return chosen, src

    async def check_health(self) -> list[Issue]:
        u = self.universe
        is_open = self.market_open()
        issues: list[Issue] = []
        if u and is_open:
            required = {i.token: i.token in u.critical_tokens for i in u.streamed}
            issues = self.validator.check_staleness(required)
            # individual stale stocks/options are summarized, not listed one by one
            minor = [i for i in issues if i.severity == "warning" and i.kind in ("stale", "missing")]
            if len(minor) > 5:
                issues = [i for i in issues if i not in minor] + [
                    Issue("stale", "warning", None, f"{len(minor)} non-critical feeds stale/missing")]
        await self._raise(issues, persist_only_new=True)
        await self.store.put_quality(issues)
        blocked = entries_blocked(issues)
        if self._was_blocked is not None and blocked != self._was_blocked:
            crit = "; ".join(i.detail for i in issues if i.severity == "critical")[:250]
            if blocked:
                await self.alerts.emit("data_disconnected", f"Market data unhealthy, new entries blocked: {crit}")
            else:
                await self.alerts.emit("data_restored", "Market data healthy again; entries allowed")
        self._was_blocked = blocked
        kinds = {(i.kind, i.severity) for i in issues}
        prev = getattr(self, "_alert_kinds", set())
        if ("disconnected", "critical") in kinds - prev:
            await self.alerts.emit("websocket_disconnected", "Market-data stream disconnected: " + "; ".join(
                i.detail for i in issues if i.kind == "disconnected")[:250])
        if {k for k in kinds - prev if k[0] == "stale" and k[1] == "critical"}:
            await self.alerts.emit("data_delay", "Critical feeds delayed: " + "; ".join(
                i.detail for i in issues if i.kind == "stale" and i.severity == "critical")[:250])
        self._alert_kinds = kinds
        await self.store.put_health({
            "broker": self.adapter.name,
            "market_open": is_open,
            "entries_blocked": entries_blocked(issues),
            "critical_issues": sum(i.severity == "critical" for i in issues),
            "warnings": sum(i.severity == "warning" for i in issues),
            "spot": self.spot,
            "last_tick_at": self.last_tick_at,
            "heartbeat_at": datetime.now(timezone.utc),
            "feed_latency_ms": self.feed_delay.summary(),
            "connection": self.adapter.conn.to_dict(),
        })
        return issues

    async def _raise(self, issues: list[Issue], persist_only_new: bool = False) -> None:
        if not issues:
            if persist_only_new:
                self._active_issue_keys = set()
            return
        if persist_only_new:
            keys = {(i.kind, i.token, i.severity) for i in issues}
            new = [i for i in issues if (i.kind, i.token, i.severity) not in self._active_issue_keys]
            self._active_issue_keys = keys
            issues = new
        for i in issues:
            (log.error if i.severity == "critical" else log.warning)("data quality %s/%s %s: %s",
                                                                     i.severity, i.kind, i.token, i.detail)
        await self.store.log_issues(issues)

    # ---- main loop -----------------------------------------------------------
    async def refresh_pinned(self) -> None:
        """Contracts with open paper positions must keep streaming even if ATM moves away."""
        tokens = {t.decode() if isinstance(t, bytes) else t for t in await self.store.r.smembers(PINNED_KEY)}
        streamed = {i.token for i in self.universe.streamed} if self.universe else set()
        pinned = [self.by_token[t] for t in tokens if t in self.by_token and t not in streamed]
        if {i.token for i in pinned} != {i.token for i in self.pinned}:
            self.pinned = pinned
            self._resubscribe = True

    async def _stream_until_rebuild(self) -> None:
        assert self.universe
        n = 0
        self._resubscribe = False
        async for t in self.adapter.stream(self.universe.streamed + self.pinned):
            await self.on_tick(t)
            n += 1
            if self._resubscribe:
                log.info("re-subscribing: %d pinned contract(s)", len(self.pinned))
                return
            if n % 200 == 0 and self.spot and needs_rebuild(self.universe, self.spot,
                                                           strikes_each_side=self.strikes_each_side):
                log.info("spot %.2f drifted from ATM %.0f, re-centring", self.spot, self.universe.atm)
                await self.rebuild_universe()
                return

    async def _periodic(self, fn, every: float) -> None:
        while True:
            try:
                await fn()
            except Exception as e:  # noqa: BLE001
                log.exception("%s failed", fn.__name__)
                if fn.__name__ in ("snapshot_chain", "refresh_pinned"):
                    await self.alerts.throttled("broker_api_failure", f"Broker API call {fn.__name__} failed: "
                                                f"{type(e).__name__}: {e}"[:300], key=fn.__name__)
            await asyncio.sleep(every)

    async def run(self) -> None:
        await self.bootstrap()
        await self.backfill()
        bg = [asyncio.create_task(self._periodic(self.check_health, 2)),
              asyncio.create_task(self._periodic(self.refresh_pinned, 5)),
              asyncio.create_task(self._periodic(self.snapshot_chain, self.chain_every_s))]
        try:
            while True:
                try:
                    await self._stream_until_rebuild()
                except Exception as e:  # noqa: BLE001
                    log.exception("stream failed")
                    self.validator.set_disconnected(str(e))
                    await asyncio.sleep(5)
                else:
                    self.validator.set_disconnected(None)
        finally:
            for t in bg:
                t.cancel()
            await self.adapter.close()
