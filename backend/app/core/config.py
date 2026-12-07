from functools import lru_cache
from typing import Literal

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    app_env: Literal["development", "testing", "paper"] = "development"
    database_url: str = "postgresql+asyncpg://patwa:patwa_dev@localhost:5432/patwa"
    redis_url: str = "redis://localhost:6379/0"

    jwt_secret: str = "change-me"
    jwt_expire_minutes: int = 480
    cors_origins: str = "http://localhost:3000"     # comma-separated; same-origin production needs none

    bootstrap_admin_email: str | None = None
    bootstrap_admin_password: str | None = None

    # Market data (Phase 1)
    broker: Literal["mock", "angelone"] = "mock"
    angel_api_key: SecretStr = SecretStr("")
    angel_client_code: SecretStr = SecretStr("")
    angel_pin: SecretStr = SecretStr("")
    angel_totp_secret: SecretStr = SecretStr("")
    data_cache_dir: str = "/tmp/patwa-cache"
    strikes_each_side: int = 10
    chain_snapshot_seconds: int = 30
    stale_after_seconds: int = 15
    backfill_days: int = 5
    index_backfill_days: int = 40          # NIFTY / future / VIX: enough 1m history to warm up the 1h and 4h EMAs

    # Notifications (Phase 9). Empty values switch the channel off.
    telegram_bot_token: SecretStr = SecretStr("")
    telegram_chat_ids: str = ""            # comma-separated
    smtp_host: str = ""
    smtp_port: int = 587
    smtp_security: Literal["starttls", "ssl", "none"] = "starttls"
    smtp_user: str = ""
    smtp_password: SecretStr = SecretStr("")
    smtp_from: str = ""
    alert_emails: str = ""                 # comma-separated

    @property
    def live_trading_enabled(self) -> bool:
        # SOW 16.4: live order placement stays disabled in the initial release,
        # regardless of any environment variable.
        return False


def production_problems(s: Settings) -> list[str]:
    """Settings that are fine on a laptop but must not reach a server (APP_ENV=paper)."""
    if s.app_env != "paper":
        return []
    out = []
    if len(s.jwt_secret) < 32 or "change-me" in s.jwt_secret:
        out.append("JWT_SECRET must be a random string of at least 32 characters")
    pw = s.bootstrap_admin_password or ""
    if pw and (len(pw) < 12 or "change-me" in pw):
        out.append("BOOTSTRAP_ADMIN_PASSWORD must be at least 12 characters (or empty once the admin exists)")
    if ":patwa_dev@" in s.database_url:
        out.append("POSTGRES_PASSWORD is still the development default")
    return out


@lru_cache
def get_settings() -> Settings:
    return Settings()
