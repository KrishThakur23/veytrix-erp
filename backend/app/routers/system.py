"""System administration: which database is in use, and a connection tester.

The tester only checks credentials. It never stores them, never switches the running
engine and never logs or returns the password. To move the app to another database, set
the environment variables (see .env.example) and restart.
"""

from __future__ import annotations

import threading
import time
from collections import defaultdict, deque
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy import text
from sqlalchemy.engine import URL
from sqlalchemy.orm import Session

from app.config import get_settings
from app.database import database_info, engine, get_db
from app.db_config import (
    BACKEND_DIR,
    SUPPORTED_BACKENDS,
    DatabaseConfigError,
    build_url_from_parts,
    check_connection,
    mask_secrets,
    mask_url,
    normalize_url,
    online_connect_args,
)
from app.models import User, UserRole
from app.schemas import (
    DatabaseInfoOut,
    DatabaseMigrationStatus,
    DatabaseTestRequest,
    DatabaseTestResult,
)
from app.services.audit import record_audit
from app.services.auth import require_roles

router = APIRouter(prefix="/api/v1/system", tags=["System Administration"])

APPLY_HINT = (
    "Credentials were only tested, not saved, and the running app still uses its current "
    "database. To switch, set ONLINE_DATABASE_URL (or DB_HOST, DB_PORT, DB_NAME, DB_USER, "
    "DB_PASSWORD) in the server's .env or environment, run `alembic upgrade head` against "
    "it, and restart the API."
)
ALLOWED_SSLMODES = {"disable", "allow", "prefer", "require", "verify-ca", "verify-full"}
MAX_URL_LENGTH = 2048

# Connection tests make the server open outbound connections, so keep them rare.
# In-process limiter (per API worker), like the login throttle.
TEST_MAX_PER_WINDOW = 10
TEST_WINDOW_SECONDS = 60
_test_attempts: dict[int, deque[float]] = defaultdict(deque)
_test_attempts_lock = threading.Lock()


def reset_database_test_throttle() -> None:
    with _test_attempts_lock:
        _test_attempts.clear()


def _enforce_test_rate_limit(user_id: int) -> None:
    now = time.monotonic()
    with _test_attempts_lock:
        attempts = _test_attempts[user_id]
        while attempts and now - attempts[0] > TEST_WINDOW_SECONDS:
            attempts.popleft()
        if len(attempts) >= TEST_MAX_PER_WINDOW:
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail="Too many connection tests. Please wait a minute and try again.",
            )
        attempts.append(now)


def _server_version(db: Session) -> str | None:
    dialect = db.get_bind().dialect.name
    query = {
        "postgresql": "SHOW server_version",
        "mysql": "SELECT VERSION()",
        "mariadb": "SELECT VERSION()",
        "sqlite": "SELECT sqlite_version()",
    }.get(dialect)
    if query is None:
        return None
    try:
        value = db.execute(text(query)).scalar()
    except Exception:  # noqa: BLE001 - informational only
        db.rollback()
        return None
    return f"{dialect} {value}" if value else None


def _migration_status(db: Session) -> DatabaseMigrationStatus | None:
    try:
        from alembic.config import Config
        from alembic.runtime.migration import MigrationContext
        from alembic.script import ScriptDirectory

        cfg = Config()
        cfg.set_main_option("script_location", str(BACKEND_DIR / "alembic").replace("%", "%%"))
        heads = ScriptDirectory.from_config(cfg).get_heads()
        current = MigrationContext.configure(db.connection()).get_current_heads()
    except Exception:  # noqa: BLE001 - informational only
        db.rollback()
        return None
    head = heads[0] if len(heads) == 1 else (", ".join(heads) or None)
    current_rev = current[0] if len(current) == 1 else (", ".join(current) or None)
    note = None
    if not current:
        note = (
            "No Alembic revision recorded (tables were created by the app at startup). "
            "If the schema already matches, run `alembic stamp head` once."
        )
    return DatabaseMigrationStatus(
        current_revision=current_rev,
        head_revision=head,
        at_head=bool(current) and set(current) == set(heads),
        note=note,
    )


def _pool_stats() -> dict[str, Any]:
    pool = engine.pool
    stats: dict[str, Any] = {"class": type(pool).__name__}
    for name in ("size", "checkedin", "checkedout", "overflow"):
        method = getattr(pool, name, None)
        if callable(method):
            try:
                stats[name] = method()
            except Exception:  # noqa: BLE001
                pass
    return stats


@router.get("/database", response_model=DatabaseInfoOut)
def get_database_info(
    db: Session = Depends(get_db),
    _actor: User = Depends(require_roles(UserRole.admin, UserRole.auditor)),
) -> DatabaseInfoOut:
    settings = get_settings()
    return DatabaseInfoOut(
        mode=database_info.mode,
        source=database_info.source,
        backend=database_info.backend,
        driver=database_info.driver,
        display_url=database_info.display_url,
        sslmode=database_info.sslmode if database_info.is_online else None,
        online_configured=settings.online_database_configured,
        local_fallback_enabled=settings.local_db_fallback_enabled,
        fallback_reason=database_info.fallback_reason,
        server_version=_server_version(db),
        migrations=_migration_status(db),
        pool=_pool_stats(),
    )


def _bad_request(detail: str) -> HTTPException:
    return HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=detail)


def _target_from_request(payload: DatabaseTestRequest) -> tuple[URL, dict[str, Any], str]:
    """Build the URL + connect args to test. Error messages never include the password."""
    sslmode = (payload.sslmode or "").strip().lower() or None
    if sslmode is not None and sslmode not in ALLOWED_SSLMODES:
        raise _bad_request(f"sslmode must be one of: {', '.join(sorted(ALLOWED_SSLMODES))}.")

    if payload.url and payload.url.strip():
        if len(payload.url) > MAX_URL_LENGTH:
            raise _bad_request("The URL is too long.")
        try:
            url = normalize_url(payload.url)
        except DatabaseConfigError as exc:
            raise _bad_request(str(exc)) from None
        source = "url"
    else:
        missing = [f for f in ("host", "name", "user") if not (getattr(payload, f) or "").strip()]
        if missing:
            raise _bad_request(
                "Provide either a connection URL, or host, database name and user "
                f"(missing: {', '.join(missing)})."
            )
        try:
            url = build_url_from_parts(
                engine=payload.engine,
                host=payload.host or "",
                port=payload.port,
                name=(payload.name or "").strip(),
                user=(payload.user or "").strip(),
                password=payload.password,
            )
        except DatabaseConfigError as exc:
            raise _bad_request(str(exc)) from None
        source = "fields"

    backend = url.get_backend_name()
    if backend not in SUPPORTED_BACKENDS:
        raise _bad_request(
            f"Unsupported database type {backend!r}. Use postgresql or mysql."
        )
    if backend == "sqlite":
        # Only in-memory SQLite: a file path would let this endpoint create files on the server.
        if url.database not in (None, "", ":memory:"):
            raise _bad_request("SQLite files can't be tested here; this checks server databases.")
        return url, {"check_same_thread": False}, source

    connect_args = online_connect_args(
        url, sslmode=sslmode, ssl_root_cert=None, connect_timeout=payload.connect_timeout
    )
    return url, connect_args, source


@router.post("/database/test", response_model=DatabaseTestResult)
def test_database_connection(
    payload: DatabaseTestRequest,
    request: Request,
    db: Session = Depends(get_db),
    actor: User = Depends(require_roles(UserRole.admin)),
) -> DatabaseTestResult:
    _enforce_test_rate_limit(actor.id)
    url, connect_args, source = _target_from_request(payload)
    result = check_connection(url, connect_args, payload.connect_timeout)
    error = mask_secrets(result.error, url, (payload.password,)) if result.error else None

    record_audit(
        db,
        actor=actor,
        action="system.database_test",
        entity_type="system",
        entity_ref="database",
        summary=(
            f"Tested a {url.get_backend_name()} connection to {url.host or 'in-memory'}: "
            f"{'succeeded' if result.ok else 'failed'}"
        ),
        # No user name, password or full URL: only where it pointed and the outcome.
        after_state={
            "backend": url.get_backend_name(),
            "host": url.host,
            "port": url.port,
            "database": url.database,
            "input": source,
            "ok": result.ok,
        },
        ip_address=request.client.host if request.client else None,
    )
    db.commit()

    return DatabaseTestResult(
        ok=result.ok,
        backend=url.get_backend_name(),
        display_url=mask_url(url),
        server_version=result.server_version,
        latency_ms=result.latency_ms,
        error=error,
        message=(
            ("Connection succeeded. " if result.ok else "Connection failed. ") + APPLY_HINT
        ),
    )
