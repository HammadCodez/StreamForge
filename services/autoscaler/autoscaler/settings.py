"""Autoscaler configuration, read once from the environment."""

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(extra="ignore")

    rabbitmq_host: str = "rabbitmq"
    rabbitmq_management_port: int = 15672
    rabbitmq_default_user: str
    rabbitmq_default_pass: str

    # A2 §4.2: poll every 10 s, at most 3 workers on one laptop
    poll_interval_s: float = 10.0
    max_workers: int = 3
    # How long the queue must want fewer workers before any are released
    cooldown_s: float = 60.0

    compose_project: str = "streamforge"
    compose_file: str = "/project/docker-compose.yml"
    worker_service: str = "worker"
    # Compose's default image name for the worker service (project-service); its version
    # label is what a rolling update moves workers to
    worker_image: str = "streamforge-worker"
    worker_metrics_port: int = 9100
    # Matches the worker's stop_grace_period: a worker that turned busy just as it was
    # chosen still gets to finish its job
    worker_stop_timeout_s: int = 600

    metrics_port: int = 9101
