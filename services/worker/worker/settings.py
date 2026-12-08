"""Worker configuration, read once from the environment."""

import socket

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(extra="ignore")

    rabbitmq_host: str = "rabbitmq"
    rabbitmq_port: int = 5672
    rabbitmq_default_user: str
    rabbitmq_default_pass: str
    # Seconds between AMQP heartbeats; the main thread keeps them flowing during encodes
    rabbitmq_heartbeat_s: int = 60

    s3_endpoint: str = "http://rustfs:9000"
    s3_region: str = "us-east-1"
    # Root key until per-service least-privilege keys exist (known gap)
    rustfs_access_key: str
    rustfs_secret_key: str

    # Where sources and HLS output are written while a job runs; cleaned after every job
    scratch_dir: str = "/scratch"
    metrics_port: int = 9100
    worker_id: str = Field(default_factory=socket.gethostname)
    # Baked into the image from the WORKER_VERSION build arg; reported with every event
    worker_version: str = "dev"
