from functools import lru_cache
from pathlib import Path
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Application settings loaded from environment variables or root .env."""

    app_name: str = "Veytrix ERP 2.0 — Intelligent Electricity Distribution Platform"
    app_version: str = "2.0.0"
    utility_name: str = "MetroGrid Power Distribution Co."
    utility_tax_id: str = "UTL-REG-90421"
    utility_address: str = "400 Energy Plaza, Grid Operations Center, Sector 7"
    database_url: str = (
        "postgresql+psycopg://erp_user:erp_password@localhost:5432/electricity_erp"
    )
    redis_url: str = "redis://localhost:6379/0"
    celery_broker_url: str = "redis://localhost:6379/0"
    celery_result_backend: str = "redis://localhost:6379/1"
    celery_always_eager: bool = True
    jwt_secret_key: str = "veytrix-erp-dev-secret-change-in-production-2026"
    jwt_algorithm: str = "HS256"
    access_token_expire_minutes: int = 720
    allowed_origins: str = "http://localhost:5173,http://127.0.0.1:5173"
    auto_seed_demo: bool = True
    default_bill_due_days: int = 15
    uploads_dir: str = str(Path(__file__).resolve().parents[1] / "uploads")

    model_config = SettingsConfigDict(
        env_file="../.env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    @property
    def cors_origins(self) -> list[str]:
        return [origin.strip() for origin in self.allowed_origins.split(",") if origin.strip()]


@lru_cache
def get_settings() -> Settings:
    return Settings()
