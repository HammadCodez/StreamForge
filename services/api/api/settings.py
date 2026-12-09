"""API configuration, read once from the environment."""

from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(extra="ignore")

    postgres_host: str = "postgres"
    postgres_port: int = 5432
    postgres_db: str
    postgres_user: str
    postgres_password: str
    # Connections per API process; Postgres is limited to 256 MiB on the laptop
    db_pool_size: int = 5

    rabbitmq_host: str = "rabbitmq"
    rabbitmq_port: int = 5672
    rabbitmq_default_user: str
    rabbitmq_default_pass: str

    # Internal S3 endpoint for server-side calls (delete, head)
    s3_endpoint: str = "http://rustfs:9000"
    # Origin the browser uploads to: presigned URLs are signed for this host, and the
    # gateway forwards /raw-uploads/ to RustFS with that Host header kept
    s3_public_endpoint: str = "http://localhost:8080"
    s3_region: str = "us-east-1"
    # Root key until per-service least-privilege keys exist (known gap)
    rustfs_access_key: str
    rustfs_secret_key: str

    # HS256 signing key for access tokens; long random value from .env
    api_jwt_secret: str
    # Token lifetime: one working day, then sign in again (F10)
    jwt_ttl_s: int = 8 * 3600
    # Shared secret the event-bridge presents on /internal routes (never routed by Nginx)
    internal_api_token: str
    # Signs playback links; the gateway checks them with the same value (FR-7)
    hls_link_secret: str


@lru_cache
def get_settings() -> Settings:
    return Settings()  # type: ignore[call-arg]  # required fields come from the environment
