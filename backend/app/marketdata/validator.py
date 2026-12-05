"""Data-quality layer (SOW 4.6). Critical issues block new paper-trade entries."""
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Literal

from app.brokers.base import Bar, Instrument, Tick

Severity = Literal["warning", "critical"]

# Max plausible move between consecutive ticks before we flag it.
MAX_JUMP = {"INDEX": 0.02, "FUT": 0.03, "EQ": 0.08, "CE": 0.6, "PE": 0.6}


@dataclass(frozen=True)
class Issue:
    kind: str           # missing | stale | invalid | duplicate | out_of_order | jump | future_ts | crossed | disconnected | candle_gap | candle_invalid
    severity: Severity
    token: str | None
    detail: str
    ts: datetime = field(default_factory=lambda: datetime.now(timezone.utc))

    def to_dict(self) -> dict:
        d = asdict(self)
        d["ts"] = self.ts.isoformat()
        return d


class DataValidator:
    def __init__(self, stale_after_s: int = 15, max_future_skew_s: int = 5):
        self.stale_after = timedelta(seconds=stale_after_s)
        self.max_skew = timedelta(seconds=max_future_skew_s)
        self.last: dict[str, Tick] = {}
        self.last_seen: dict[str, datetime] = {}
        self.connection_issue: Issue | None = None

    # ---- per tick ------------------------------------------------------------
    def check_tick(self, t: Tick, inst: Instrument | None, now: datetime | None = None) -> tuple[bool, list[Issue]]:
        """Returns (accept, issues). Rejected ticks must not update state."""
        now = now or datetime.now(timezone.utc)
        crit = "critical" if inst and inst.kind in ("INDEX", "FUT") else "warning"
        issues: list[Issue] = []
        if t.ltp is None or t.ltp <= 0:
            return False, [Issue("invalid", crit, t.token, f"non-positive LTP {t.ltp}")]
        if t.ts - now > self.max_skew:
            return False, [Issue("future_ts", "warning", t.token, f"tick ts {t.ts.isoformat()} ahead of clock")]
        prev = self.last.get(t.token)
        if prev is not None:
            if t.seq is not None and prev.seq is not None and t.seq == prev.seq:
                return False, [Issue("duplicate", "warning", t.token, f"seq {t.seq} repeated")]
            if t.ts < prev.ts:
                return False, [Issue("out_of_order", "warning", t.token, "timestamp went backwards")]
            if t.ts == prev.ts and t.ltp == prev.ltp and t.volume == prev.volume and t.oi == prev.oi:
                return False, [Issue("duplicate", "warning", t.token, "identical to previous tick")]
            limit = MAX_JUMP.get(inst.kind if inst else "EQ", 0.1)
            move = abs(t.ltp / prev.ltp - 1)
            if move > limit:
                issues.append(Issue("jump", "warning", t.token, f"{move:.1%} move vs previous tick"))
        if t.bid and t.ask and t.bid > t.ask:
            issues.append(Issue("crossed", "warning", t.token, f"bid {t.bid} > ask {t.ask}"))
        self.last[t.token] = t
        self.last_seen[t.token] = now
        return True, issues

    # ---- periodic ------------------------------------------------------------
    def check_staleness(self, required: dict[str, bool], now: datetime | None = None) -> list[Issue]:
        """required: token -> is_critical. Call only during market hours."""
        now = now or datetime.now(timezone.utc)
        out = []
        for token, critical in required.items():
            seen = self.last_seen.get(token)
            sev: Severity = "critical" if critical else "warning"
            if seen is None:
                out.append(Issue("missing", sev, token, "no data received"))
            elif now - seen > self.stale_after:
                out.append(Issue("stale", sev, token, f"no update for {(now - seen).seconds}s"))
        if self.connection_issue:
            out.append(self.connection_issue)
        return out

    def set_disconnected(self, detail: str | None) -> None:
        self.connection_issue = Issue("disconnected", "critical", None, detail) if detail else None


def check_candles(bars: list[Bar], step: timedelta, token: str) -> list[Issue]:
    """OHLC sanity and intraday gaps (gaps across sessions are normal)."""
    out = []
    for b in bars:
        if not (b.low <= min(b.open, b.close) and b.high >= max(b.open, b.close)) or b.low <= 0:
            out.append(Issue("candle_invalid", "warning", token, f"bad OHLC at {b.ts.isoformat()}"))
    for a, b in zip(bars, bars[1:]):
        gap = b.ts - a.ts
        if b.ts.date() == a.ts.date() and gap > step:
            out.append(Issue("candle_gap", "warning", token,
                             f"{int(gap / step) - 1} missing candle(s) after {a.ts.isoformat()}"))
    return out


def entries_blocked(issues: list[Issue]) -> bool:
    return any(i.severity == "critical" for i in issues)
