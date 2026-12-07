"""Backtest replay (SOW 12). Pure: give it History + config, it returns trades and results.

Per session, minute by minute:
  1. every symbol's completed 1m bar goes through the SAME CandleSet + IndicatorEngine as live;
  2. option-chain snapshots up to that moment drive fills and position management (SimBook);
  3. when an active-timeframe NIFTY candle closes, AnalysisInputs are rebuilt from data stamped
     at or before that moment, and the SAME analysis.run + decision.decide produce the decision.
"""

from bisect import bisect_left
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Callable

from app.analysis.engine import run as analyse
from app.analysis.inputs import AnalysisInputs, ContractQuote, StockInput
from app.backtest.broker import SimBook, SimTrade
from app.backtest.conditions import classify
from app.backtest.history import MIN, ChainRow, History, session_minutes
from app.candles.builder import TIMEFRAMES, CandleSet, warmup_sessions
from app.decision.engine import decide
from app.indicators.engine import IndicatorEngine
from app.marketdata.clock import IST
from app.mtf.engine import combine, view
from app.strategy.config import StrategyConfig


@dataclass
class Symbols:
    nifty: str
    vix: str | None
    futures: list[str]                     # candidates; the most active one is used each session
    stocks: dict[str, tuple[str, float | None]]   # name -> (candle symbol, index weight)


@dataclass
class Track:
    key: str
    candles: CandleSet
    engines: dict[str, IndicatorEngine]


@dataclass
class Output:
    books: dict[str, SimBook]
    day_tags: dict[date, list[str]] = field(default_factory=dict)
    decisions: dict[str, int] = field(default_factory=dict)      # tf -> confirmed decisions evaluated
    coverage: dict = field(default_factory=dict)


def _symbol(expiry: str, strike: float, side: str) -> str:
    return f"NIFTY{date.fromisoformat(expiry):%d%b%y}{strike:g}{side}".upper()


def _atm_iv(rows: dict[tuple[float, str], ChainRow], spot: float) -> float | None:
    if not rows:
        return None
    k = min({s for s, _ in rows}, key=lambda s: abs(s - spot))
    ivs = [r.iv for side in ("CE", "PE") if (r := rows.get((k, side))) and r.iv]
    return sum(ivs) / len(ivs) if ivs else None


def needed_warmup(cfg: StrategyConfig, timeframes: list[str]) -> int:
    """Sessions to replay before the start: the configured minimum, raised so the trend EMA is ready on
    every tested timeframe and on the higher one (a 4h EMA50 needs 25 sessions)."""
    need = cfg.indicators.params().bars_needed()
    tfs = {*timeframes, cfg.timeframes.higher}
    return max([cfg.backtest.warmup_days, *(warmup_sessions(tf, need) for tf in tfs if tf in TIMEFRAMES)])


class Replay:
    def __init__(self, h: History, cfg: StrategyConfig, sym: Symbols, timeframes: list[str],
                 progress: Callable[[float], None] | None = None):
        self.h, self.cfg, self.sym, self.tfs = h, cfg, sym, timeframes
        self.progress = progress or (lambda _: None)
        self.params = cfg.indicators.params()
        self.tracks: dict[str, Track] = {}
        self.out = Output({tf: SimBook(cfg, tf, cfg.backtest.lot_size) for tf in timeframes},
                          decisions={tf: 0 for tf in timeframes})
        self.future_symbol: str | None = None
        self.cov = {"sessions": 0, "decision_points": 0, "with_chain": 0, "blocked_by_data": 0,
                    "missing_nifty_minutes": 0}

    # ---- indicators (same classes as the live candle worker) ------------------------
    def _track(self, key: str) -> Track:
        if key not in self.tracks:
            self.tracks[key] = Track(key, CandleSet(list(TIMEFRAMES)),
                                     {tf: IndicatorEngine(self.params, TIMEFRAMES[tf]) for tf in TIMEFRAMES})
        return self.tracks[key]

    def _snap(self, key: str, tf: str) -> dict | None:
        t = self.tracks.get(key)
        last = t.engines[tf].last if t else None
        return last.to_dict() if last else None

    def _feed_minute(self, m: datetime) -> set[str]:
        """Feed bar `m` of every symbol; returns NIFTY timeframes that closed with this minute."""
        pairs = [("nifty", self.sym.nifty)]
        if self.sym.vix:
            pairs.append(("vix", self.sym.vix))
        if self.future_symbol:
            pairs.append(("future", self.future_symbol))
        pairs += [(name, s) for name, (s, _) in self.sym.stocks.items()]
        closed: set[str] = set()
        for key, s in pairs:
            se = self.h.series.get(s)
            b = se.last_before(m + MIN) if se else None
            if b is None or b.ts != m:
                if key == "nifty":
                    self.cov["missing_nifty_minutes"] += 1
                continue
            t = self._track(key)
            for tf, bar in t.candles.on_minute_bar(b):
                t.engines[tf].update(bar)
                if key == "nifty":
                    closed.add(tf)
        return closed

    def _pick_future(self, day: date) -> None:
        """Most active futures contract over the previous session (no peeking at today's volume)."""
        best, best_n = None, -1
        day0 = datetime.combine(day, datetime.min.time(), tzinfo=IST)
        for s in self.sym.futures:
            se = self.h.series.get(s)
            if not se:
                continue
            n = bisect_left(se.ts, day0) - bisect_left(se.ts, day0 - timedelta(days=5))
            i = bisect_left(se.ts, day0)
            has_today = i < len(se.ts) and se.ts[i] < day0 + timedelta(days=1)
            if has_today and n > best_n:
                best, best_n = s, n
        if best != self.future_symbol:
            self.future_symbol = best
            self.tracks.pop("future", None)   # new contract: fresh indicators, as the live worker would

    # ---- inputs at decision time (mirrors InputLoader.load, from history) ------------
    def _quote_fn(self):
        lot = self.cfg.backtest.lot_size

        def quote(token: str, t: datetime) -> ChainRow | None:
            exp, strike, side = token.split(":")
            _, rows = self.h.chains.at(exp, t)
            return rows.get((float(strike), side))
        self._lot = lot
        return quote

    def inputs(self, T: datetime, tf: str) -> AnalysisInputs:
        cfg, h = self.cfg, self.h
        nifty = h.series[self.sym.nifty].last_before(T)
        day = T.astimezone(IST).date()
        expiries = [e for e in h.chains.expiries_on(day) if h.chains.at(e, T)[0]]
        expiry = expiries[0] if expiries else None
        x = AnalysisInputs(now=T, timeframe=tf, spot=nifty.close if nifty else None, strike_step=None,
                           expiry=date.fromisoformat(expiry) if expiry else None)
        if expiry:
            ts, rows = h.chains.at(expiry, T)
            strikes = sorted({k for k, _ in rows})
            x.strike_step = min((b - a for a, b in zip(strikes, strikes[1:])), default=None)
            exp_d = date.fromisoformat(expiry)

            def cq(r: ChainRow) -> ContractQuote:
                return ContractQuote(f"{expiry}:{r.strike:g}:{r.side}", _symbol(expiry, r.strike, r.side), r.strike,
                                     r.side, exp_d, cfg.backtest.lot_size, r.ltp, r.bid, r.ask, r.bid_qty,
                                     r.ask_qty, r.volume, r.oi, r.iv, r.delta, r.gamma, r.theta, r.vega)
            x.chain_ts, x.chain = ts, {k: cq(r) for k, r in rows.items()}
            x.chain_prev_ts, prev = h.chains.at(expiry, ts - timedelta(minutes=cfg.analysis.oi.interval_minutes))
            x.chain_prev = {k: cq(r) for k, r in prev.items()}
            if x.spot:
                x.atm_iv = _atm_iv(rows, x.spot)
                _, then = h.chains.at(expiry, T - timedelta(minutes=cfg.contract.iv_trend_minutes))
                x.atm_iv_then = _atm_iv(then, x.spot)
        fut = h.series.get(self.future_symbol) if self.future_symbol else None
        if fut:
            a, b = fut.last_before(T), fut.last_before(T - timedelta(minutes=cfg.analysis.oi.interval_minutes))
            if a and b:
                x.fut_price_change = a.close - b.close
                x.fut_oi_change = a.oi - b.oi if a.oi is not None and b.oi is not None else None
        vs = h.series.get(self.sym.vix) if self.sym.vix else None
        if vs and (v := vs.last_before(T)):
            x.vix, x.vix_prev_close = v.close, vs.prev_session_close(T)
            w = vs.last_before(T - timedelta(minutes=cfg.analysis.vix.spike_window_minutes))
            x.vix_window_change_pct = (v.close / w.close - 1) * 100 if w and w.close else None
        rv = self._snap("nifty", "5m")
        x.realized_vol = rv.get("realized_vol") if rv else None
        x.nifty, x.future = self._snap("nifty", tf), self._snap("future", tf)
        idx, fu = self.tracks.get("nifty"), self.tracks.get("future")
        views = {t: view(t, idx.engines[t].last if idx else None, fu.engines[t].last if fu else None,
                         self.params.high_rel_volume) for t in TIMEFRAMES}
        x.mtf = combine(views, tf, cfg.timeframes.higher).to_dict()
        for name, (s, w) in self.sym.stocks.items():
            se = h.series.get(s)
            last = se.last_before(T) if se else None
            ind = self._snap(name, tf) or {}
            x.stocks.append(StockInput(name, w, last.close if last else None,
                                       se.prev_session_close(T) if se else None, ind.get("vwap"), ind.get("close"),
                                       ind.get("wma_fast"), ind.get("wma_slow"), ind.get("rel_volume")))
        # data-quality rule: no fresh chain or no NIFTY bar -> entries blocked (as the live validator does)
        x.data_blocked = (x.chain_ts is None or (T - x.chain_ts).total_seconds() > cfg.backtest.max_chain_age_s
                          or nifty is None or (T - nifty.ts).total_seconds() > 180)
        return x

    def decision(self, T: datetime, tf: str) -> dict:
        x = self.inputs(T, tf)
        res = analyse(x, self.cfg)
        d = decide({**res.to_dict(), "trigger": f"close_{tf}"}, self.cfg, f"close_{tf}").to_dict()
        d["_data_blocked"] = x.data_blocked
        d["_has_chain"] = x.chain_ts is not None
        return d

    # ---- main loop -----------------------------------------------------------
    def run(self, start: date, end: date) -> Output:
        quote = self._quote_fn()
        warm = self.h.warmup_sessions(start, needed_warmup(self.cfg, self.tfs))
        days = self.h.sessions_in(start, end)
        for d in warm:
            self._pick_future(d)
            for m in session_minutes(d):
                self._feed_minute(m)
        for i, day in enumerate(days):
            self.cov["sessions"] += 1
            self._pick_future(day)
            for b in self.out.books.values():
                b.new_day(day)
            minutes = session_minutes(day)
            last_snap = None
            for m in minutes:
                T = m + MIN
                closed = self._feed_minute(m)
                # option quotes stamped in (m, T]: fills and position management happen in time order
                for ts in self.h.chains.times_between(m, T):
                    last_snap = ts
                    for b in self.out.books.values():
                        b.on_snapshot(ts, quote)
                for tf in self.tfs:
                    if tf in closed:
                        d = self.decision(T, tf)
                        self.out.decisions[tf] += 1
                        self.cov["decision_points"] += 1
                        self.cov["with_chain"] += d["_has_chain"]
                        self.cov["blocked_by_data"] += d["_data_blocked"]
                        self.out.books[tf].on_decision(d, T, quote, d["_data_blocked"])
            close_ts = last_snap or minutes[-1] + MIN
            for b in self.out.books.values():
                b.end_of_day(close_ts, quote)
            self._tag_day(day)
            self.progress((i + 1) / max(len(days), 1))
        self.out.coverage = self.cov
        return self.out

    def _tag_day(self, day: date) -> None:
        se = self.h.series[self.sym.nifty]
        day0 = datetime.combine(day, datetime.min.time(), tzinfo=IST)
        bars = [b for t, b in zip(se.ts, se.bars) if day0 <= t < day0 + timedelta(days=1)]
        vs = self.h.series.get(self.sym.vix) if self.sym.vix else None
        vbars = [b for t, b in zip(vs.ts, vs.bars) if day0 <= t < day0 + timedelta(days=1)] if vs else []
        self.out.day_tags[day] = classify(day, bars, se.prev_session_close(day0 + timedelta(hours=10)),
                                          vbars[0].open if vbars else None, vbars[-1].close if vbars else None,
                                          list(self.h.chains.by_expiry), self.cfg.backtest.conditions)


def trade_rows(out: Output) -> list[dict]:
    rows = []
    for tf, b in out.books.items():
        for t in b.trades:
            rows.append(trade_dict(t, out.day_tags.get(t.entry_ts.astimezone(IST).date(), [])))
    return rows


def trade_dict(t: SimTrade, tags: list[str]) -> dict:
    d = t.decision
    risk = (t.entry_price - t.initial_stop) * t.initial_qty
    return {"id": t.id, "timeframe": t.timeframe, "symbol": t.symbol, "direction": t.direction, "expiry": t.expiry,
            "strike": t.strike, "qty": t.initial_qty, "entry_ts": t.entry_ts, "entry_price": t.entry_price,
            "initial_stop": t.initial_stop, "exit_ts": t.exit_ts, "exit_price": t.exit_price,
            "exit_reason": t.exit_reason, "gross_pnl": round(t.gross, 2), "charges": round(t.charges, 2),
            "realized_pnl": round(t.realized, 2), "initial_risk": round(risk, 2) if risk > 0 else None,
            "classification": d.get("classification"), "condition": d.get("condition"),
            "bullish_score": d.get("bullish_score"), "bearish_score": d.get("bearish_score"),
            "market_conditions": tags, "strategy_version": None,
            "detail": {"exits": t.exits, "entry_fill": d.get("entry_fill"), "contract_score": d.get("contract_score"),
                       "decision_ts": d.get("ts")}}


