"""SmartAPI WebSocket 2.0 ("smart-stream") client and binary packet parser.

Packet layout (little-endian) per SmartAPI WebSocket 2.0 docs:
  0      mode (1=LTP, 2=Quote, 3=SnapQuote)     1   exchange type
  2-27   token (null-terminated ascii)          27  sequence (int64)
  35     exchange timestamp ms (int64)          43  LTP in paise (int64)        -> 51 bytes (LTP)
  51     last qty, avg price, volume (int64), total buy/sell qty (double),
         open, high, low, close (int64)                                          -> 123 bytes (Quote)
  123    last trade ts, OI (int64), OI change % (double)
  147    best-5 depth: 10 x {flag int16 (1=buy), qty int64, price int64, orders int16}
  347    upper/lower circuit, 52w high/low (int64)                               -> 379 bytes (SnapQuote)
"""
import asyncio
import json
import logging
import struct
from collections.abc import AsyncIterator
from datetime import datetime, timezone

import websockets

from app.brokers.base import DepthLevel, Instrument, Tick

log = logging.getLogger(__name__)

WS_URL = "wss://smartapisocket.angelone.in/smart-stream"
EXCHANGE_TYPE = {"NSE": 1, "NFO": 2, "BSE": 3, "BFO": 4, "MCX": 5}
MODE_LTP, MODE_QUOTE, MODE_SNAP = 1, 2, 3
SOURCE = "angelone_ws"

_HDR = struct.Struct("<BB25sqqq")          # 51
_QUOTE = struct.Struct("<qqqddqqqq")        # 72 -> 123
_SNAP = struct.Struct("<qqd")               # 24 -> 147
_DEPTH = struct.Struct("<hqqh")             # 20 x 10 -> 347


def _p(paise: int) -> float:
    return paise / 100.0


def parse_packet(buf: bytes) -> Tick:
    mode, _exch, raw_token, seq, ts_ms, ltp = _HDR.unpack_from(buf, 0)
    token = raw_token.split(b"\x00", 1)[0].decode()
    ts = datetime.fromtimestamp(ts_ms / 1000, tz=timezone.utc)
    kw: dict = {}
    if mode >= MODE_QUOTE and len(buf) >= 123:
        _lq, avg, vol, tbq, tsq, o, h, lo, c = _QUOTE.unpack_from(buf, 51)
        kw.update(avg_price=_p(avg), volume=vol, total_buy_qty=tbq, total_sell_qty=tsq,
                  open=_p(o), high=_p(h), low=_p(lo), prev_close=_p(c))
    if mode >= MODE_SNAP and len(buf) >= 347:
        _lts, oi, _oi_chg_pct = _SNAP.unpack_from(buf, 123)
        bids, asks = [], []
        for i in range(10):
            flag, qty, price, orders = _DEPTH.unpack_from(buf, 147 + i * 20)
            if price <= 0:
                continue
            (bids if flag == 1 else asks).append(DepthLevel(_p(price), qty, orders))
        kw.update(oi=oi, depth_bids=tuple(bids), depth_asks=tuple(asks))
        if bids:
            kw.update(bid=bids[0].price, bid_qty=bids[0].qty)
        if asks:
            kw.update(ask=asks[0].price, ask_qty=asks[0].qty)
    return Tick(token=token, ts=ts, ltp=_p(ltp), source=SOURCE, seq=seq, **kw)


def subscribe_message(insts: list[Instrument], mode: int, action: int = 1) -> str:
    groups: dict[int, list[str]] = {}
    for i in insts:
        groups.setdefault(EXCHANGE_TYPE[i.exchange], []).append(i.token)
    return json.dumps({
        "correlationID": "patwatoli",
        "action": action,
        "params": {"mode": mode, "tokenList": [{"exchangeType": k, "tokens": v} for k, v in groups.items()]},
    })


async def stream(*, jwt: str, api_key: str, client_code: str, feed_token: str,
                 insts: list[Instrument], mode: int = MODE_SNAP,
                 relogin=None, max_backoff: float = 30.0, stats=None) -> AsyncIterator[Tick]:
    """Yields ticks forever; reconnects with exponential backoff and sends heartbeats."""
    backoff = 1.0
    while True:
        headers = {"Authorization": jwt, "x-api-key": api_key,
                   "x-client-code": client_code, "x-feed-token": feed_token}
        try:
            async with websockets.connect(WS_URL, additional_headers=headers, ping_interval=None,
                                          max_size=2**20) as ws:
                await ws.send(subscribe_message(insts, mode))
                log.info("angelone ws: subscribed %d tokens (mode %d)", len(insts), mode)
                if stats:
                    stats.up()
                backoff = 1.0
                hb = asyncio.create_task(_heartbeat(ws))
                try:
                    async for msg in ws:
                        if isinstance(msg, bytes) and len(msg) >= 51:
                            yield parse_packet(msg)
                        elif isinstance(msg, str) and msg != "pong":
                            log.warning("angelone ws: %s", msg[:200])
                finally:
                    hb.cancel()
        except asyncio.CancelledError:
            raise
        except Exception as e:  # noqa: BLE001 - any failure means reconnect
            log.warning("angelone ws disconnected: %s; retry in %.0fs", e, backoff)
            if stats:
                stats.down(f"{type(e).__name__}: {e}")
            if relogin and ("401" in str(e) or "403" in str(e)):
                jwt, feed_token = await relogin()
        await asyncio.sleep(backoff)
        backoff = min(backoff * 2, max_backoff)


async def _heartbeat(ws) -> None:
    while True:
        await asyncio.sleep(10)
        await ws.send("ping")
