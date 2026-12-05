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


@lru_cache
def get_settings() -> Settings:
    return Settings()
