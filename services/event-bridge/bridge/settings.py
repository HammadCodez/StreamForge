"""Event-bridge configuration, read once from the environment."""

from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(extra="ignore")

    # Bearer token RustFS sends with every webhook (RUSTFS_NOTIFY_WEBHOOK_AUTH_TOKEN_PRIMARY)
    rustfs_webhook_token: str
    # The bridge's own credential for the API's /internal routes
    internal_api_token: str
    api_url: str = "http://api:8000"

    rabbitmq_host: str = "rabbitmq"
    rabbitmq_port: int = 5672
    rabbitmq_default_user: str
    rabbitmq_default_pass: str


@lru_cache
def get_settings() -> Settings:
    return Settings()  # type: ignore[call-arg]  # required fields come from the environment
