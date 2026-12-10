from functools import lru_cache
from pathlib import Path
from urllib.parse import quote_plus

from pydantic import Field, computed_field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Centralized environment-driven configuration."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    # Application
    app_name: str = Field(default="TSG Inter IIT Submission Validator")
    app_env: str = Field(default="development")
    app_version: str = Field(default="0.1.0")
    log_level: str = Field(default="INFO")

    # API
    backend_host: str = Field(default="0.0.0.0")
    backend_port: int = Field(default=8000)
    api_v1_prefix: str = Field(default="/api/v1")
    cors_origins: str = Field(default="http://localhost:5173,http://127.0.0.1:5173")

    # PostgreSQL
    postgres_user: str = Field(default="tsg_validator")
    postgres_password: str = Field(default="tsg_local_dev_password")
    postgres_db: str = Field(default="tsg_submission_validator")
    postgres_host: str = Field(default="postgres")
    postgres_port: int = Field(default=5432)
    database_url_override: str | None = Field(default=None, alias="DATABASE_URL")

    # Redis & RQ
    redis_host: str = Field(default="redis")
    redis_port: int = Field(default=6379)
    redis_db: int = Field(default=0)
    redis_url_override: str | None = Field(default=None, alias="REDIS_URL")
    rq_default_queue: str = Field(default="submissions")
    rq_job_timeout: int = Field(default=1800)

    # Storage
    storage_root: Path = Field(default=Path("/app/storage"))
    storage_limit_mb: int = Field(default=5120, ge=64)

    # Stage 1 Ingestion, Archive Extraction & Conversion Limits
    max_upload_size_mb: int = Field(default=250, ge=1)
    max_extracted_size_mb: int = Field(default=1024, ge=1)
    max_file_count: int = Field(default=500, ge=1)
    max_archive_nesting_depth: int = Field(default=2, ge=0)
    max_decompression_ratio: float = Field(default=100.0, gt=1.0)
    nested_archive_policy: str = Field(default="extract_limited")
    conversion_timeout_seconds: int = Field(default=120, ge=5)
    jpeg_composite_background: str = Field(default="#FFFFFF")
    jpeg_quality: int = Field(default=95, ge=50, le=100)

    @computed_field  # type: ignore[prop-decorator]
    @property
    def max_upload_size_bytes(self) -> int:
        return self.max_upload_size_mb * 1024 * 1024

    @computed_field  # type: ignore[prop-decorator]
    @property
    def max_extracted_size_bytes(self) -> int:
        return self.max_extracted_size_mb * 1024 * 1024

    @computed_field  # type: ignore[prop-decorator]
    @property
    def storage_limit_bytes(self) -> int:
        return self.storage_limit_mb * 1024 * 1024

    @computed_field  # type: ignore[prop-decorator]
    @property
    def cors_origins_list(self) -> list[str]:
        return [
            origin.strip()
            for origin in self.cors_origins.split(",")
            if origin.strip()
        ]

    @computed_field  # type: ignore[prop-decorator]
    @property
    def database_url(self) -> str:
        if self.database_url_override:
            return self.database_url_override
        encoded_user = quote_plus(self.postgres_user)
        encoded_password = quote_plus(self.postgres_password)
        return (
            f"postgresql+psycopg2://{encoded_user}:{encoded_password}"
            f"@{self.postgres_host}:{self.postgres_port}/{self.postgres_db}"
        )

    @computed_field  # type: ignore[prop-decorator]
    @property
    def redis_url(self) -> str:
        if self.redis_url_override:
            return self.redis_url_override
        return f"redis://{self.redis_host}:{self.redis_port}/{self.redis_db}"


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
