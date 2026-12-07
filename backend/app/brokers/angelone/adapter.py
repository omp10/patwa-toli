import logging
from collections.abc import AsyncIterator
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from app.brokers.angelone import ws
from app.brokers.angelone.instruments import fetch_master, parse_master
from app.brokers.angelone.session import AngelSession
from app.brokers.base import Bar, DepthLevel, Instrument, Interval, MarketDataAdapter, OptionGreeks, Tick

log = logging.getLogger(__name__)
IST = ZoneInfo("Asia/Kolkata")

HIST = "/rest/secure/angelbroking/historical/v1/getCandleData"
QUOTE = "/rest/secure/angelbroking/market/v1/quote/"
GREEKS = "/rest/secure/angelbroking/marketData/v1/optionGreek"

INTERVALS = {"1m": "ONE_MINUTE", "3m": "THREE_MINUTE", "5m": "FIVE_MINUTE",
             "10m": "TEN_MINUTE", "15m": "FIFTEEN_MINUTE", "30m": "THIRTY_MINUTE", "1h": "ONE_HOUR"}
# 4h has no SmartAPI interval: it is always resampled from 1m by the candle builder.
MAX_DAYS = {"1m": 30, "3m": 60, "5m": 100, "10m": 100, "15m": 200, "30m": 200, "1h": 400}  # per-request window limits


def _f(v) -> float | None:
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def _i(v) -> int | None:
    f = _f(v)
    return int(f) if f is not None else None


def parse_quote(q: dict, now: datetime) -> Tick:
    depth = q.get("depth") or {}
    bids = tuple(DepthLevel(float(d["price"]), int(d["quantity"]), int(d.get("orders", 0)))
                 for d in depth.get("buy", []) if _f(d.get("price")))
    asks = tuple(DepthLevel(float(d["price"]), int(d["quantity"]), int(d.get("orders", 0)))
                 for d in depth.get("sell", []) if _f(d.get("price")))
    ts = now
    if q.get("exchFeedTime"):
        try:
            ts = datetime.strptime(q["exchFeedTime"], "%d-%b-%Y %H:%M:%S").replace(tzinfo=IST)
        except ValueError:
            pass
    return Tick(
        token=str(q["symbolToken"]), ts=ts, ltp=float(q["ltp"]), source="angelone_rest",
        volume=_i(q.get("tradeVolume")), oi=_i(q.get("opnInterest")),
        bid=bids[0].price if bids else None, ask=asks[0].price if asks else None,
        bid_qty=bids[0].qty if bids else None, ask_qty=asks[0].qty if asks else None,
        open=_f(q.get("open")), high=_f(q.get("high")), low=_f(q.get("low")), prev_close=_f(q.get("close")),
        avg_price=_f(q.get("avgPrice")), total_buy_qty=_f(q.get("totBuyQuan")),
        total_sell_qty=_f(q.get("totSellQuan")), depth_bids=bids, depth_asks=asks,
    )


class AngelOneAdapter(MarketDataAdapter):
    name = "angelone"

    def __init__(self, session: AngelSession, constituents: set[str], cache_dir: Path):
        self.s = session
        self.constituents = constituents
        self.cache_dir = cache_dir

    async def connect(self) -> None:
        await self.s.login()

    async def close(self) -> None:
        await self.s.logout()

    async def instruments(self) -> list[Instrument]:
        rows = await fetch_master(self.cache_dir, datetime.now(IST).date())
        return parse_master(rows, self.constituents)

    async def history(self, inst: Instrument, interval: Interval, start: datetime, end: datetime) -> list[Bar]:
        bars: list[Bar] = []
        win = timedelta(days=MAX_DAYS[interval])
        t = start
        while t < end:
            t2 = min(t + win, end)
            data = await self.s.call("POST", HIST, {
                "exchange": inst.exchange, "symboltoken": inst.token, "interval": INTERVALS[interval],
                "fromdate": t.astimezone(IST).strftime("%Y-%m-%d %H:%M"),
                "todate": t2.astimezone(IST).strftime("%Y-%m-%d %H:%M"),
            }) or []
            for row in data:
                ts, o, h, lo, c, v = row[:6]
                bars.append(Bar(datetime.fromisoformat(ts), float(o), float(h), float(lo), float(c), int(v)))
            t = t2
        return bars

    async def snapshot(self, insts: list[Instrument]) -> list[Tick]:
        out: list[Tick] = []
        now = datetime.now(IST)
        for i in range(0, len(insts), 50):  # quote API: max 50 tokens per call
            chunk = insts[i:i + 50]
            groups: dict[str, list[str]] = {}
            for inst in chunk:
                groups.setdefault(inst.exchange, []).append(inst.token)
            data = await self.s.call("POST", QUOTE, {"mode": "FULL", "exchangeTokens": groups}) or {}
            out += [parse_quote(q, now) for q in data.get("fetched", [])]
            for miss in data.get("unfetched", []):
                log.warning("angelone quote unfetched: %s", miss)
        return out

    async def option_greeks(self, underlying: str, expiry: date) -> list[OptionGreeks]:
        data = await self.s.call("POST", GREEKS, {"name": underlying, "expirydate": expiry.strftime("%d%b%Y").upper()})
        out = []
        for g in data or []:
            try:
                out.append(OptionGreeks(expiry, float(g["strikePrice"]), g["optionType"], float(g["delta"]),
                                        float(g["gamma"]), float(g["theta"]), float(g["vega"]),
                                        float(g["impliedVolatility"])))
            except (KeyError, ValueError):
                continue
        return out

    async def _relogin(self):
        await self.s.login()
        return self.s.jwt, self.s.feed_token

    def stream(self, insts: list[Instrument]) -> AsyncIterator[Tick]:
        assert self.s.jwt and self.s.feed_token, "connect() first"
        return ws.stream(jwt=self.s.jwt, api_key=self.s.api_key, client_code=self.s.client_code,
                         feed_token=self.s.feed_token, insts=insts, relogin=self._relogin,
                         stats=self.conn)
