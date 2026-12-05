"""AnalysisInputs <-> JSON, so a stored decision can be re-run exactly (SOW 14.5)."""
from dataclasses import asdict, fields
from datetime import date, datetime

from app.analysis.inputs import AnalysisInputs, ContractQuote, StockInput

_DT = ("now", "chain_ts", "chain_prev_ts")


def _quote(d: dict) -> ContractQuote:
    return ContractQuote(**{**d, "expiry": date.fromisoformat(d["expiry"])})


def dump(x: AnalysisInputs) -> dict:
    d = {f.name: getattr(x, f.name) for f in fields(x) if f.name not in ("chain", "chain_prev", "stocks")}
    for k in _DT:
        d[k] = d[k].isoformat() if d[k] else None
    d["expiry"] = x.expiry.isoformat() if x.expiry else None
    q = lambda c: {**asdict(c), "expiry": c.expiry.isoformat()}   # noqa: E731
    d["chain"] = [q(c) for c in x.chain.values()]
    d["chain_prev"] = [q(c) for c in x.chain_prev.values()]
    d["stocks"] = [asdict(s) for s in x.stocks]
    return d


def load(d: dict) -> AnalysisInputs:
    d = dict(d)
    for k in _DT:
        d[k] = datetime.fromisoformat(d[k]) if d.get(k) else None
    d["expiry"] = date.fromisoformat(d["expiry"]) if d.get("expiry") else None
    chain = [_quote(c) for c in d.pop("chain", [])]
    prev = [_quote(c) for c in d.pop("chain_prev", [])]
    stocks = [StockInput(**s) for s in d.pop("stocks", [])]
    x = AnalysisInputs(**d)
    x.chain = {(c.strike, c.side): c for c in chain}
    x.chain_prev = {(c.strike, c.side): c for c in prev}
    x.stocks = stocks
    return x
