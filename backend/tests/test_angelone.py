import struct
from datetime import date, datetime, timezone

from app.brokers.angelone.adapter import parse_quote
from app.brokers.angelone.instruments import parse_master
from app.brokers.angelone.ws import parse_packet, subscribe_message


def _packet(mode=3, token="43650", ltp=12345, ts_ms=1733390100000):
    b = struct.pack("<BB25sqqq", mode, 2, token.encode(), 77, ts_ms, ltp)
    if mode >= 2:
        b += struct.pack("<qqqddqqqq", 75, 12000, 987654, 1500.0, 2500.0, 11000, 13000, 10500, 11800)
    if mode >= 3:
        b += struct.pack("<qqd", ts_ms, 4_500_000, 3.2)
        levels = [(1, 750, 12340, 4), (1, 1500, 12335, 6)] + [(1, 0, 0, 0)] * 3 \
            + [(0, 600, 12350, 3), (0, 900, 12355, 5)] + [(0, 0, 0, 0)] * 3
        for lv in levels:
            b += struct.pack("<hqqh", *lv)
        b += struct.pack("<qqqq", 20000, 5, 30000, 100)
    return b


def test_parse_snapquote_packet():
    assert len(_packet()) == 379
    t = parse_packet(_packet())
    assert t.token == "43650" and t.ltp == 123.45 and t.seq == 77
    assert t.ts == datetime.fromtimestamp(1733390100, tz=timezone.utc)
    assert t.volume == 987654 and t.open == 110.0 and t.prev_close == 118.0
    assert t.oi == 4_500_000
    assert (t.bid, t.bid_qty, t.ask, t.ask_qty) == (123.4, 750, 123.5, 600)
    assert len(t.depth_bids) == 2 and len(t.depth_asks) == 2


def test_parse_ltp_packet():
    p = _packet(mode=1)
    assert len(p) == 51
    t = parse_packet(p)
    assert t.ltp == 123.45 and t.volume is None and t.oi is None


def test_subscribe_message_groups_by_exchange():
    from app.brokers.base import Instrument
    insts = [Instrument("99926000", "Nifty 50", "NIFTY", "NSE", "INDEX", None, None, 1, 0.05),
             Instrument("43650", "X", "NIFTY", "NFO", "CE", date(2026, 12, 8), 24000, 75, 0.05)]
    import json
    m = json.loads(subscribe_message(insts, 3))
    assert m["action"] == 1 and m["params"]["mode"] == 3
    assert {"exchangeType": 1, "tokens": ["99926000"]} in m["params"]["tokenList"]
    assert {"exchangeType": 2, "tokens": ["43650"]} in m["params"]["tokenList"]


def test_parse_master_filters_and_scales():
    rows = [
        {"token": "99926000", "symbol": "Nifty 50", "name": "NIFTY", "expiry": "", "strike": "0.000000",
         "lotsize": "1", "instrumenttype": "AMXIDX", "exch_seg": "NSE", "tick_size": "0.000000"},
        {"token": "43650", "symbol": "NIFTY08DEC2624000CE", "name": "NIFTY", "expiry": "08DEC2026",
         "strike": "2400000.000000", "lotsize": "75", "instrumenttype": "OPTIDX", "exch_seg": "NFO",
         "tick_size": "5.000000"},
        {"token": "35001", "symbol": "NIFTY29DEC26FUT", "name": "NIFTY", "expiry": "29DEC2026",
         "strike": "-1.000000", "lotsize": "75", "instrumenttype": "FUTIDX", "exch_seg": "NFO",
         "tick_size": "10.000000"},
        {"token": "2885", "symbol": "RELIANCE-EQ", "name": "RELIANCE", "expiry": "", "strike": "-1.000000",
         "lotsize": "1", "instrumenttype": "", "exch_seg": "NSE", "tick_size": "10.000000"},
        {"token": "1", "symbol": "BANKNIFTY08DEC2650000CE", "name": "BANKNIFTY", "expiry": "08DEC2026",
         "strike": "5000000.000000", "lotsize": "30", "instrumenttype": "OPTIDX", "exch_seg": "NFO",
         "tick_size": "5.000000"},
    ]
    out = {i.token: i for i in parse_master(rows, {"RELIANCE"})}
    assert set(out) == {"99926000", "43650", "35001", "2885"}
    ce = out["43650"]
    assert ce.kind == "CE" and ce.strike == 24000.0 and ce.expiry == date(2026, 12, 8)
    assert ce.lot_size == 75 and ce.tick_size == 0.05
    assert out["35001"].kind == "FUT" and out["35001"].tick_size == 0.1
    assert out["2885"].kind == "EQ" and out["2885"].name == "RELIANCE"


def test_parse_quote_full():
    q = {"exchange": "NFO", "tradingSymbol": "NIFTY08DEC2624000CE", "symbolToken": "43650", "ltp": 123.45,
         "open": 110, "high": 130, "low": 105, "close": 118, "avgPrice": 120.1, "tradeVolume": 987654,
         "opnInterest": 4500000, "totBuyQuan": 1500, "totSellQuan": 2500,
         "exchFeedTime": "05-Dec-2026 10:15:00",
         "depth": {"buy": [{"price": 123.4, "quantity": 750, "orders": 4}],
                   "sell": [{"price": 123.5, "quantity": 600, "orders": 3}]}}
    t = parse_quote(q, datetime.now(timezone.utc))
    assert t.oi == 4500000 and t.bid == 123.4 and t.ask == 123.5 and t.prev_close == 118
    assert t.ts.utcoffset().total_seconds() == 5.5 * 3600
