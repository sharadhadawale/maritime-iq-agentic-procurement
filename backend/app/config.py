"""Settings, read from environment variables or the repository's .env file."""

from functools import lru_cache
from pathlib import Path
from typing import Annotated, Literal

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

    # Tests use "test_" to get their own databases beside the demo ones.
    database_prefix: str = Field(default="", pattern=r"^([a-z]+_)?$")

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
    # One wait per retry, so the number of retries is bounded.
    worker_retry_delays_ms: tuple[Annotated[int, Field(ge=10, le=600_000)], ...] = Field(
        default=(1_000, 5_000, 30_000), min_length=1, max_length=10
    )
    worker_poll_seconds: float = Field(default=0.5, gt=0, le=60)
    vessel_retry_max_seconds: int = Field(default=60, ge=1, le=3600)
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
