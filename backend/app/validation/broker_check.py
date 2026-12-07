"""Checks a broker connection end to end before trusting it with paper trading:
login, instrument master, history, quotes, option Greeks and (in market hours) the live stream.

    python -m app.validation.broker_check                    # uses BROKER from .env
    python -m app.validation.broker_check --stream-seconds 120

The result is printed, saved in Redis (validation:broker:last) and shown in the System Health report.
"""
import argparse
import asyncio
import json
import time
from collections import defaultdict
from dataclasses import asdict, dataclass
from datetime import date, datetime, timedelta, timezone


from app.brokers.base import Instrument, MarketDataAdapter, Tick
from app.marketdata.clock import IST, is_market_open
from app.marketdata.universe import Universe, build_universe

RESULT_KEY = "validation:broker:last"


@dataclass
class Check:
    name: str
    status: str            # pass / warn / fail / skip
    detail: str
    ms: int = 0


class Run:
    def __init__(self):
        self.checks: list[Check] = []

    def add(self, name, status, detail, t0=None):
        self.checks.append(Check(name, status, detail, int((time.monotonic() - t0) * 1000) if t0 else 0))

    @property
    def verdict(self) -> str:
        s = {c.status for c in self.checks}
        return "fail" if "fail" in s else "warn" if "warn" in s else "pass"


def session_minutes(day: date) -> list[datetime]:
    start = datetime(day.year, day.month, day.day, 9, 15, tzinfo=IST)
    return [start + timedelta(minutes=i) for i in range(375)]


def last_sessions(today: date, n: int) -> list[date]:
    out, d = [], today
    while len(out) < n:
        d -= timedelta(days=1)
        if d.weekday() < 5:
            out.append(d)
    return sorted(out)


def grade_history(bars, days: list[date]) -> tuple[str, str]:
    """Session-aligned 1m bars: how many are missing, misaligned or outside the session."""
    if not bars:
        return "fail", "no bars returned"
    have = {b.ts.astimezone(IST).replace(second=0, microsecond=0) for b in bars}
    odd = [b for b in bars if b.ts.second or b.ts.astimezone(IST).time() < datetime.min.time().replace(hour=9, minute=15)
           or b.ts.astimezone(IST).time() >= datetime.min.time().replace(hour=15, minute=30)]
    by_day = defaultdict(int)
    for t in have:
        by_day[t.date()] += 1
    traded = [d for d in days if by_day.get(d)]          # holidays return nothing
    expected = 375 * len(traded)
    got = sum(by_day[d] for d in traded)
    missing = expected - got
    detail = f"{len(bars)} bars over {len(traded)} session(s); {missing} missing minute(s); {len(odd)} off-session/unaligned"
    if odd or not traded:
        return "fail", detail
    return ("pass" if missing <= 2 * len(traded) else "warn"), detail


def grade_quotes(ticks: list[Tick], wanted: list[Instrument], market_open: bool, now: datetime) -> list[tuple]:
    out = []
    by = {t.token: t for t in ticks}
    miss = [i.symbol for i in wanted if i.token not in by]
    out.append(("quotes: coverage", "pass" if not miss else "fail" if len(miss) == len(wanted) else "warn",
                f"{len(by)}/{len(wanted)} returned" + (f"; missing {', '.join(miss[:5])}" if miss else "")))
    opts = [by[i.token] for i in wanted if i.kind in ("CE", "PE") and i.token in by]
    if opts:
        two_sided = [t for t in opts if t.bid and t.ask and t.ask >= t.bid > 0]
        with_oi = [t for t in opts if t.oi]
        with_depth = [t for t in opts if t.depth_bids or t.bid_qty]
        spreads = sorted((t.ask - t.bid) / ((t.ask + t.bid) / 2) * 100 for t in two_sided)
        med = spreads[len(spreads) // 2] if spreads else None
        st = "pass" if len(two_sided) == len(opts) and len(with_oi) == len(opts) else "warn" if two_sided else \
            ("warn" if not market_open else "fail")
        out.append(("quotes: option fields", st,
                    f"{len(two_sided)}/{len(opts)} two-sided, {len(with_oi)} with OI, {len(with_depth)} with depth"
                    + (f", median spread {med:.2f}%" if med is not None else "")
                    + ("" if market_open else " (market closed: books may be empty)")))
    if market_open and ticks:
        ages = sorted((now - t.ts).total_seconds() for t in ticks)
        p90 = ages[int(len(ages) * 0.9)]
        out.append(("quotes: freshness", "pass" if p90 < 10 else "warn" if p90 < 60 else "fail",
                    f"90% of quotes are under {p90:.1f}s old"))
    return out


def grade_greeks(rows, spot: float, step: float) -> tuple[str, str]:
    if not rows:
        return "warn", "broker returned no option Greeks (local Black-Scholes Greeks are used instead)"
    bad = [g for g in rows if (g.side == "CE" and not 0 <= g.delta <= 1) or (g.side == "PE" and not -1 <= g.delta <= 0)
           or g.gamma < 0 or g.vega < 0]
    atm = [g for g in rows if abs(g.strike - spot) <= step / 2 + 1e-9]
    atm_d = ", ".join(f"{g.side} {g.delta:+.2f}" for g in sorted(atm, key=lambda g: g.side))
    ok_atm = all(0.3 <= abs(g.delta) <= 0.7 for g in atm)
    st = "fail" if len(bad) > len(rows) // 10 else "pass" if ok_atm and not bad else "warn"
    return st, f"{len(rows)} rows, {len(bad)} with impossible values; ATM delta {atm_d or 'n/a'}"


def grade_stream(counts: dict[str, int], gaps: dict[str, float], lags: list[float], tokens: dict[str, str],
                 seconds: float) -> list[tuple]:
    silent = [tokens[t] for t in tokens if not counts.get(t)]
    total = sum(counts.values())
    out = [("stream: ticks", "fail" if total == 0 else "warn" if silent else "pass",
            f"{total} ticks in {seconds:.0f}s from {len(tokens) - len(silent)}/{len(tokens)} instruments"
            + (f"; silent: {', '.join(silent[:5])}" if silent else ""))]
    if gaps:
        worst = max(gaps.items(), key=lambda kv: kv[1])
        out.append(("stream: max gap", "pass" if worst[1] < 15 else "warn",
                    f"longest silence {worst[1]:.1f}s on {tokens.get(worst[0], worst[0])}"))
    if lags:
        lags = sorted(lags)
        p50, p95 = lags[len(lags) // 2], lags[int(len(lags) * 0.95)]
        out.append(("stream: latency", "pass" if p95 < 2 else "warn" if p95 < 10 else "fail",
                    f"exchange-to-us delay median {p50:.2f}s, 95th pct {p95:.2f}s (includes clock skew)"))
    return out


async def run_checks(adapter: MarketDataAdapter, stream_seconds: float = 60, strikes: int = 2,
                     now: datetime | None = None, force_stream: bool = False) -> dict:
    run = Run()
    now = now or datetime.now(timezone.utc)
    market_open = is_market_open(now)
    today = now.astimezone(IST).date()

    t0 = time.monotonic()
    try:
        await adapter.connect()
        run.add("login", "pass", f"connected to {adapter.name}", t0)
    except Exception as e:  # noqa: BLE001
        run.add("login", "fail", f"{type(e).__name__}: {e}"[:300], t0)
        return _result(run, adapter, now, market_open)

    try:
        t0 = time.monotonic()
        insts = await adapter.instruments()
        kinds = defaultdict(int)
        for i in insts:
            kinds[i.kind] += 1
        idx = next((i for i in insts if i.kind == "INDEX" and i.name == "NIFTY"), None)
        vix = next((i for i in insts if i.kind == "INDEX" and i.name == "INDIA VIX"), None)
        from app.marketdata.constituents import load_constituents
        want = {c.symbol for c in load_constituents()}
        eqs = {i.name for i in insts if i.kind == "EQ"} | {i.symbol for i in insts if i.kind == "EQ"}
        found = len([w for w in want if w in eqs])
        st = "fail" if not idx or not kinds["CE"] else "warn" if not vix or not kinds["FUT"] or found < len(want) else "pass"
        run.add("instrument master", st, f"{len(insts)} instruments: {dict(kinds)}; NIFTY index {'ok' if idx else 'MISSING'}, "
                f"VIX {'ok' if vix else 'MISSING'}, {found}/{len(want)} NIFTY 50 stocks", t0)
        if not idx:
            return _result(run, adapter, now, market_open)

        t0 = time.monotonic()
        days = last_sessions(today + timedelta(days=1), 3)
        days = [d for d in days if d < today or not market_open]
        start = datetime(days[0].year, days[0].month, days[0].day, 9, 15, tzinfo=IST)
        end = datetime(days[-1].year, days[-1].month, days[-1].day, 15, 30, tzinfo=IST)
        bars = await adapter.history(idx, "1m", start, end)
        st, detail = grade_history(bars, days)
        run.add("history: NIFTY 1m", st, detail, t0)
        spot = bars[-1].close if bars else None

        t0 = time.monotonic()
        base = await adapter.snapshot([i for i in (idx, vix) if i])
        spot = next((t.ltp for t in base if t.token == idx.token and t.ltp), spot)
        if not spot:
            run.add("spot", "fail", "no NIFTY price from quotes or history", t0)
            return _result(run, adapter, now, market_open)
        u: Universe = build_universe(insts, spot, today, strikes)
        run.add("option universe", "pass", f"spot {spot:.2f}, nearest expiry {u.expiry}, step {u.strike_step:g}, "
                f"ATM {u.atm:g}, {len(u.options)} options in +/-{strikes} strikes; expiries {', '.join(map(str, u.expiries[:4]))}", t0)

        t0 = time.monotonic()
        wanted = [i for i in (u.index, u.vix, u.future) if i] + u.options
        ticks = await adapter.snapshot(wanted)
        for name, st, detail in grade_quotes(ticks, wanted, market_open, now):
            run.add(name, st, detail, t0)

        t0 = time.monotonic()
        try:
            g = await adapter.option_greeks("NIFTY", u.expiry)
            st, detail = grade_greeks(g, spot, u.strike_step)
        except NotImplementedError:
            st, detail = "skip", "adapter has no broker Greeks"
        except Exception as e:  # noqa: BLE001
            st, detail = "warn", f"broker Greeks failed: {type(e).__name__}: {e}"[:300]
        run.add("option greeks", st, detail, t0)

        if (market_open or force_stream) and stream_seconds > 0:
            t0 = time.monotonic()
            counts, last, gaps, lags = defaultdict(int), {}, {}, []
            tokens = {i.token: i.symbol for i in wanted}

            async def consume():
                async for t in adapter.stream(wanted):
                    mono = time.monotonic()
                    counts[t.token] += 1
                    if t.token in last:
                        gaps[t.token] = max(gaps.get(t.token, 0), mono - last[t.token])
                    last[t.token] = mono
                    lags.append((datetime.now(timezone.utc) - t.ts).total_seconds())
            try:
                await asyncio.wait_for(consume(), stream_seconds)
            except asyncio.TimeoutError:
                pass
            except Exception as e:  # noqa: BLE001
                run.add("stream", "fail", f"{type(e).__name__}: {e}"[:300], t0)
            for tok, seen in last.items():   # a feed that went quiet before the end counts as a gap too
                gaps[tok] = max(gaps.get(tok, 0), time.monotonic() - seen)
            for name, st, detail in grade_stream(counts, gaps, lags, tokens, time.monotonic() - t0):
                run.add(name, st, detail, t0)
        else:
            run.add("stream", "skip", "market closed: run again between 09:15 and 15:30 IST on a trading day")
    except Exception as e:  # noqa: BLE001
        run.add("unexpected error", "fail", f"{type(e).__name__}: {e}"[:300])
    finally:
        try:
            await adapter.close()
        except Exception:  # noqa: BLE001
            pass
    return _result(run, adapter, now, market_open)


def _result(run: Run, adapter, now, market_open) -> dict:
    return {"ts": now.isoformat(), "broker": adapter.name, "market_open": market_open, "verdict": run.verdict,
            "checks": [asdict(c) for c in run.checks]}


def print_result(res: dict) -> None:
    print(f"\nBroker check: {res['broker']}  {res['ts']}  market {'OPEN' if res['market_open'] else 'closed'}")
    for c in res["checks"]:
        print(f"  [{c['status'].upper():4s}] {c['name']:22s} {c['detail']}" + (f"  ({c['ms']} ms)" if c["ms"] else ""))
    print(f"Verdict: {res['verdict'].upper()}\n")


async def _main(a) -> int:
    from app.brokers.registry import make_adapter
    from app.core.config import get_settings
    from app.core.redis import connect
    s = get_settings()
    try:
        adapter = make_adapter(s)
    except RuntimeError as e:
        print(f"Cannot start: {e}")
        return 2
    res = await run_checks(adapter, a.stream_seconds, a.strikes, force_stream=a.force_stream)
    print_result(res)
    try:
        await connect(s.redis_url).set(RESULT_KEY, json.dumps(res))
    except Exception as e:  # noqa: BLE001
        print(f"(could not save the result to Redis: {e})")
    return {"pass": 0, "warn": 0, "fail": 1}[res["verdict"]]


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--stream-seconds", type=float, default=60)
    ap.add_argument("--strikes", type=int, default=2, help="option strikes each side of ATM to check")
    ap.add_argument("--force-stream", action="store_true", help="try the stream even when the market is closed")
    raise SystemExit(asyncio.run(_main(ap.parse_args())))


if __name__ == "__main__":
    main()
