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


class DuplicateLimits(BaseSettings):
    """Similarity in percent from which two names need a person to look at them."""

    model_config = SettingsConfigDict(
        env_file=REPO_ROOT / ".env", env_prefix="ERP_", extra="ignore"
    )
    duplicate_name_threshold: int = Field(default=85, ge=50, le=100)
    duplicate_other_country_threshold: int = Field(default=93, ge=50, le=100)


class Settings(_Base, DuplicateLimits):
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
    # The model only fills gaps that the rules leave. "mock" never fills any.
    model_provider: Literal["mock", "claude"] = "mock"
    model_name: str = "claude-opus-5-6"
    model_timeout_seconds: float = Field(default=60, gt=0, le=300)
    anthropic_api_key: SecretStr = Field(
        default=SecretStr(""),
        validation_alias=AliasChoices("anthropic_api_key", "ANTHROPIC_API_KEY"),
    )

    max_upload_mb: int = Field(default=10, ge=1, le=12)
    max_pages: int = Field(default=40, ge=1, le=200)
    parse_timeout_seconds: float = Field(default=90, gt=0, le=600)
    ocr_dpi: int = Field(default=200, ge=100, le=300)
    # The folder that holds eng.traineddata. Without it, scans cannot be read.
    tessdata_dir: Path | None = None

    scoring_policy_file: Path = Path(__file__).parent / "policies" / "scoring-2026.1.json"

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
