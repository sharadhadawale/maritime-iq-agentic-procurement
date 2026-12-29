"""Settings, read from environment variables or the repository's .env file."""

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import AliasChoices, Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

REPO_ROOT = Path(__file__).resolve().parents[2]


class _Base(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=REPO_ROOT / ".env", env_prefix="ERP_", extra="ignore"
    )

    # Not "localhost": Windows tries IPv6 first and the SQL Server driver times out.
    mongo_host: str = "127.0.0.1"
    mongo_port: int = 27017
    sqlserver_host: str = "127.0.0.1"
    sqlserver_port: int = 1433
    # Local containers use a self-signed certificate. Keep this off elsewhere.
    sqlserver_trust_certificate: bool = False

    # One credential per database. None of them opens another client's data.
    jcds_password: SecretStr
    registry_northstar_password: SecretStr
    registry_bluewake_password: SecretStr
    sql_northstar_password: SecretStr
    sql_bluewake_password: SecretStr

    def registry_password(self, client_id: str) -> str:
        return getattr(self, f"registry_{client_id}_password").get_secret_value()

    def sql_password(self, client_id: str) -> str:
        return getattr(self, f"sql_{client_id}_password").get_secret_value()


class Settings(_Base):
    """Used by the API and the worker. Holds no administrator credentials."""

    # Safe by default: demo sign-in exists only when this is explicitly "local".
    environment: Literal["local", "test", "production"] = "production"
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"

    # Required, with no default, so the API cannot start on a known secret.
    jwt_secret: SecretStr = Field(min_length=32)
    jwt_ttl_minutes: int = Field(default=60, ge=1, le=720)

    rabbitmq_host: str = "127.0.0.1"
    rabbitmq_port: int = 5672
    rabbitmq_user: str = "erp"
    rabbitmq_password: SecretStr = Field(
        validation_alias=AliasChoices("rabbitmq_password", "ERP_RABBITMQ_PASSWORD")
    )
    worker_max_attempts: int = Field(default=3, ge=1, le=10)
    worker_retry_delay_ms: int = Field(default=5000, ge=10, le=600_000)
    worker_heartbeat_file: Path | None = None

    health_timeout_seconds: float = Field(default=2.0, gt=0, le=10)
    model_provider: Literal["mock", "claude"] = "mock"
    otel_console: bool = False


class AdminSettings(_Base):
    """Used only by the one-off bootstrap job."""

    environment: Literal["local", "test", "production"] = "production"
    mongo_root_password: SecretStr = Field(
        validation_alias=AliasChoices("mongo_root_password", "ERP_MONGO_ROOT_PASSWORD")
    )
    sqlserver_password: SecretStr = Field(
        validation_alias=AliasChoices("sqlserver_password", "ERP_SQLSERVER_PASSWORD")
    )


@lru_cache
def get_settings() -> Settings:
    return Settings()
