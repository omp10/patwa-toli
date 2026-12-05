from pathlib import Path

from app.brokers.base import MarketDataAdapter
from app.core.config import Settings
from app.marketdata.constituents import load_constituents


def make_adapter(s: Settings) -> MarketDataAdapter:
    symbols = [c.symbol for c in load_constituents()]
    if s.broker == "angelone":
        from app.brokers.angelone.adapter import AngelOneAdapter
        from app.brokers.angelone.session import AngelSession

        missing = [k for k in ("angel_api_key", "angel_client_code", "angel_pin", "angel_totp_secret")
                   if not getattr(s, k).get_secret_value()]
        if missing:
            raise RuntimeError(f"BROKER=angelone but missing: {', '.join(m.upper() for m in missing)}")
        session = AngelSession(s.angel_api_key.get_secret_value(), s.angel_client_code.get_secret_value(),
                               s.angel_pin.get_secret_value(), s.angel_totp_secret.get_secret_value())
        return AngelOneAdapter(session, set(symbols), Path(s.data_cache_dir))
    from app.brokers.mock import MockAdapter
    return MockAdapter(constituents=symbols)
