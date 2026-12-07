"""Backtest jobs: queued from the API, run by the `backtest` worker (CPU work in a thread)."""
import asyncio
import json
import logging
import threading
from datetime import date, datetime, time, timezone

from redis.asyncio import Redis
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.backtest.engine import Replay, Symbols, needed_warmup
from app.backtest.history import History, utc
from app.backtest.report import build
from app.db.models import BacktestRun, BacktestTrade, Candle, ConfigVersion, PaperTrade
from app.marketdata.clock import IST
from app.marketdata.constituents import load_constituents
from app.marketdata.store import UNIVERSE_KEY
from app.strategy.config import StrategyConfig
from app.strategy.store import active_config

log = logging.getLogger(__name__)
QUEUE = "backtest:queue"


class Cancelled(Exception):
    pass


def deep_merge(base: dict, over: dict) -> dict:
    out = dict(base)
    for k, v in (over or {}).items():
        out[k] = deep_merge(out[k], v) if isinstance(v, dict) and isinstance(out.get(k), dict) else v
    return out


async def effective_config(sessions: async_sessionmaker[AsyncSession], version_id: int | None,
                           overrides: dict | None) -> tuple[int, StrategyConfig]:
    """A saved strategy version (default: the active one) plus this run's overrides (SOW 12.2)."""
    if version_id is None:
        vid, cfg = await active_config(sessions)
        base = cfg.model_dump(mode="json")
    else:
        async with sessions() as s:
            row = await s.get(ConfigVersion, version_id)
        if not row:
            raise ValueError(f"strategy version {version_id} not found")
        vid, base = row.id, row.config
    return vid, StrategyConfig.model_validate(deep_merge(base, overrides or {}))


async def resolve_symbols(r: Redis, sessions: async_sessionmaker[AsyncSession]) -> Symbols:
    raw = await r.get(UNIVERSE_KEY)
    if not raw:
        raise ValueError("market-data universe unknown: start the marketdata worker once so symbols are known")
    u = json.loads(raw)
    weights = {c.symbol: c.weight for c in load_constituents()}
    async with sessions() as s:
        futs = (await s.execute(select(Candle.symbol).where(Candle.timeframe == "1m", Candle.symbol.like("NIFTY%FUT"))
                                .distinct())).scalars().all()
    return Symbols(u["index"]["symbol"], u["vix"]["symbol"] if u.get("vix") else None, sorted(futs),
                   {st["name"]: (st["symbol"], weights.get(st["name"])) for st in u.get("stocks", [])})


async def run_job(run_id: str, r: Redis, sessions: async_sessionmaker[AsyncSession]) -> None:
    async with sessions() as s:
        run = await s.get(BacktestRun, run_id)
        if not run or run.status != "queued":
            return
        p, cfg_json = dict(run.params), dict(run.config)
        run.status, run.started_at = "running", datetime.now(timezone.utc)
        await s.commit()
    cancel, progress = threading.Event(), {"v": 0.0}

    def on_progress(v: float) -> None:
        progress["v"] = v
        if cancel.is_set():
            raise Cancelled()

    async def watch() -> None:
        while True:
            await asyncio.sleep(2)
            async with sessions() as s:
                row = await s.get(BacktestRun, run_id)
                if row.status == "cancelling":
                    cancel.set()
                row.progress = round(progress["v"] * 100, 1)
                await s.commit()

    watcher = asyncio.create_task(watch())
    try:
        cfg = StrategyConfig.model_validate(cfg_json)
        start, end = date.fromisoformat(p["from"]), date.fromisoformat(p["to"])
        tfs = p.get("timeframes") or cfg.backtest.timeframes
        sym = await resolve_symbols(r, sessions)
        h = await History.load(sessions, [sym.nifty, *( [sym.vix] if sym.vix else []), *sym.futures,
                                          *(v[0] for v in sym.stocks.values())],
                               start, end, needed_warmup(cfg, tfs), p.get("allow_synthetic", True))
        if not h.sessions_in(start, end):
            raise ValueError("no NIFTY 1m history in this date range")
        out = await asyncio.to_thread(Replay(h, cfg, sym, tfs, on_progress).run, start, end)
        live = await _paper_trades(sessions, start, end)
        results, rows = build(out, cfg.risk.capital, cfg.timeframes.active if cfg.timeframes.active in tfs else tfs[-1],
                              p.get("oos_pct", 30), p.get("wf_sessions", 5), live, sorted(h.chains.sources))
        async with sessions() as s:
            for t in rows:
                s.add(BacktestTrade(run_id=run_id, **{k: v for k, v in t.items()
                                                      if k not in ("id", "initial_risk", "strategy_version")}))
            row = await s.get(BacktestRun, run_id)
            row.results, row.status, row.progress = results, "done", 100.0
            row.finished_at = datetime.now(timezone.utc)
            await s.commit()
        log.info("backtest %s done: %d trades", run_id, len(rows))
    except Cancelled:
        await _finish(sessions, run_id, "cancelled", None)
    except Exception as e:  # noqa: BLE001
        log.exception("backtest %s failed", run_id)
        await _finish(sessions, run_id, "failed", f"{type(e).__name__}: {e}")
    finally:
        watcher.cancel()


async def _finish(sessions, run_id: str, status: str, error: str | None) -> None:
    async with sessions() as s:
        await s.execute(update(BacktestRun).where(BacktestRun.id == run_id).values(
            status=status, error=error, finished_at=datetime.now(timezone.utc)))
        await s.commit()


async def _paper_trades(sessions, start: date, end: date) -> list[dict]:
    """Closed live paper trades in the same range, for the backtest-vs-paper comparison (SOW 12.6)."""
    lo = datetime.combine(start, time.min, tzinfo=IST)
    hi = datetime.combine(end, time.max, tzinfo=IST)
    async with sessions() as s:
        rows = (await s.execute(select(PaperTrade).where(PaperTrade.status == "CLOSED", PaperTrade.entry_ts >= lo,
                                                         PaperTrade.entry_ts <= hi))).scalars().all()
    return [{"entry_ts": utc(t.entry_ts), "exit_ts": utc(t.exit_ts), "realized_pnl": t.realized_pnl,
             "gross_pnl": t.gross_pnl, "charges": t.charges, "direction": t.direction, "exit_reason": t.exit_reason,
             "initial_risk": (t.entry_price - t.initial_stop) * t.initial_qty or None} for t in rows]


async def worker(r: Redis, sessions: async_sessionmaker[AsyncSession]) -> None:
    async with sessions() as s:   # a restart interrupts any run in progress
        await s.execute(update(BacktestRun).where(BacktestRun.status.in_(["running", "cancelling"])).values(
            status="failed", error="interrupted: backtest worker restarted"))
        queued = (await s.execute(select(BacktestRun.id).where(BacktestRun.status == "queued")
                                  .order_by(BacktestRun.created_at))).scalars().all()
        await s.commit()
    pending = list(queued)
    while True:
        run_id = pending.pop(0) if pending else None
        if run_id is None:
            item = await r.blpop(QUEUE, timeout=30)
            if not item:
                continue
            run_id = item[1].decode() if isinstance(item[1], bytes) else item[1]
        await run_job(run_id, r, sessions)
