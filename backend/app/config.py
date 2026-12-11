from functools import lru_cache
from pathlib import Path

from pydantic import SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

# Repository root (…/veytrix-erp). The .env file lives here, so resolve it from this
# file instead of the current working directory: `alembic`, `uvicorn`, `pytest` and the
# helper scripts are not always started from backend/.
_REPO_ROOT = Path(__file__).resolve().parents[2]

# Development-only placeholder. Startup is refused in production while this is in use.
INSECURE_DEV_JWT_SECRET = "veytrix-erp-dev-secret-change-in-production-2026"


class Settings(BaseSettings):
    """Application settings loaded from environment variables or root .env."""

    app_name: str = "Veytrix ERP 2.0 — Intelligent Electricity Distribution Platform"
    app_version: str = "2.0.0"
    # "development" (default) or "production". Production turns on the safety checks in
    # `_check_production_safety` below.
    environment: str = "development"
    utility_name: str = "MetroGrid Power Distribution Co."
    utility_tax_id: str = "UTL-REG-90421"
    utility_address: str = "400 Energy Plaza, Grid Operations Center, Sector 7"
    # Local database (docker-compose PostgreSQL by default). Used whenever no online
    # database credentials are set below.
    database_url: str = (
        "postgresql+psycopg://erp_user:erp_password@localhost:5432/electricity_erp"
    )
    # --- Online (hosted) database, optional. See app/db_config.py for the resolution order.
    # Either a full URL from the provider (postgres://, postgresql://, postgresql+psycopg://,
    # mysql+pymysql://) ...
    online_database_url: str | None = None
    # ... or discrete fields. All of DB_HOST, DB_USER, DB_PASSWORD and DB_NAME must be set.
    db_engine: str = "postgresql"  # "postgresql" or "mysql" (mysql needs PyMySQL installed)
    db_host: str | None = None
    db_port: int | None = None
    db_name: str | None = None
    db_user: str | None = None
    db_password: str | None = None
    # TLS for online databases (libpq sslmode: disable, require, verify-ca, verify-full).
    db_sslmode: str = "require"
    db_ssl_root_cert: str | None = None
    db_connect_timeout: int = 10
    # Connection pool for server databases (PostgreSQL/MySQL, local or online).
    db_pool_size: int = 5
    db_max_overflow: int = 10
    db_pool_recycle: int = 1800
    # Development convenience: when no online credentials are set and the local DATABASE_URL
    # server can't be reached at startup, use the SQLite file backend/local_veytrix.db.
    # Always off in production, and never used when online credentials are set.
    local_db_fallback: bool = True
    redis_url: str = "redis://localhost:6379/0"
    celery_broker_url: str = "redis://localhost:6379/0"
    celery_result_backend: str = "redis://localhost:6379/1"
    celery_always_eager: bool = True
    jwt_secret_key: str = INSECURE_DEV_JWT_SECRET
    jwt_algorithm: str = "HS256"
    access_token_expire_minutes: int = 720
    max_upload_bytes: int = 5 * 1024 * 1024
    allowed_origins: str = "http://localhost:5173,http://127.0.0.1:5173"
    auto_seed_demo: bool = True
    default_bill_due_days: int = 15
    uploads_dir: str = str(Path(__file__).resolve().parents[1] / "uploads")

    # ---- SAP IS-U integration (off by default; see README "SAP IS-U integration") ----
    # Master switch. While false nothing is queued or sent; the IS-U style business
    # features (plausibility checks, dunning, move-in/move-out) work either way.
    sap_isu_enabled: bool = False
    # "mock" (deterministic in-process connector, no network) or "odata" (real SAP
    # Gateway OData calls). "odata" without a base URL / credentials falls back to mock.
    sap_isu_mode: str = "mock"
    sap_isu_base_url: str = ""
    # SAP logon client, sent as the `sap-client` query parameter (e.g. "100").
    sap_isu_client: str = ""
    sap_isu_username: str = ""
    # SecretStr keeps the value out of reprs and logs; it is never returned by the API.
    sap_isu_password: SecretStr = SecretStr("")
    sap_isu_verify_ssl: bool = True
    sap_isu_timeout_seconds: float = 15.0
    sap_isu_company_code: str = ""
    # IS-U division of the installations/contracts; "01" is electricity in the standard.
    sap_isu_division: str = "01"
    sap_isu_country: str = ""
    sap_isu_currency: str = "USD"
    # OData service root and per-object entity set overrides (JSON object, e.g.
    # {"BusinessPartner": "/sap/opu/odata/sap/API_BUSINESS_PARTNER/A_BusinessPartner"}).
    # Service and entity set names differ per SAP release and customer; match them to
    # the target system before switching to "odata".
    sap_isu_service_path: str = "/sap/opu/odata/sap/ZISU_INTEGRATION_SRV"
    sap_isu_entity_set_overrides: str = ""
    sap_isu_max_attempts: int = 5
    sap_isu_retry_base_seconds: int = 60

    # ---- IS-U style meter reading plausibility (implausible MR results) ----
    # A reading is flagged when consumption is below expected*(1-lower%) or above
    # expected*(1+upper%), expected = average daily consumption x days since last reading.
    mr_plausibility_lower_tolerance_percent: float = 50.0
    mr_plausibility_upper_tolerance_percent: float = 100.0
    mr_plausibility_history_readings: int = 6

    # ---- FI-CA style dunning procedure (days past due date per dunning level) ----
    dunning_level1_days: int = 7
    dunning_level2_days: int = 21
    dunning_level3_days: int = 45
    dunning_min_amount: float = 1.0

    model_config = SettingsConfigDict(
        env_file=str(_REPO_ROOT / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    @field_validator(
        "online_database_url",
        "db_host",
        "db_port",
        "db_name",
        "db_user",
        "db_password",
        "db_ssl_root_cert",
        mode="before",
    )
    @classmethod
    def _blank_is_unset(cls, value: object) -> object:
        """Treat `DB_HOST=` (empty) like an unset variable."""
        if isinstance(value, str) and not value.strip():
            return None
        return value

    @property
    def is_production(self) -> bool:
        return self.environment.strip().lower() in {"production", "prod"}

    @property
    def online_database_configured(self) -> bool:
        """True when any online database credential is set (full URL or DB_* fields)."""
        return bool(
            self.online_database_url
            or self.db_host
            or self.db_user
            or self.db_password
            or self.db_name
        )

    @property
    def local_db_fallback_enabled(self) -> bool:
        """The SQLite fallback is a development aid only; production must fail loudly."""
        return self.local_db_fallback and not self.is_production

    @model_validator(mode="after")
    def _check_production_safety(self) -> "Settings":
        """Refuse to boot a production instance with development-only defaults.

        A known JWT secret lets anyone mint an admin token, and the demo seed creates
        accounts for every role with one published password.
        """
        if not self.is_production:
            return self
        problems: list[str] = []
        if self.jwt_secret_key == INSECURE_DEV_JWT_SECRET or len(self.jwt_secret_key) < 32:
            problems.append(
                "JWT_SECRET_KEY must be set to a random value of at least 32 characters "
                "(e.g. `python -c \"import secrets; print(secrets.token_urlsafe(48))\"`)."
            )
        if self.auto_seed_demo:
            problems.append("AUTO_SEED_DEMO must be false (demo users share a published password).")
        if any(o == "*" for o in self.cors_origins):
            problems.append("ALLOWED_ORIGINS must list explicit origins, not '*'.")
        if problems:
            raise ValueError("Unsafe production configuration: " + " ".join(problems))
        return self

    @property
    def cors_origins(self) -> list[str]:
        return [origin.strip() for origin in self.allowed_origins.split(",") if origin.strip()]


@lru_cache
def get_settings() -> Settings:
    return Settings()
