"""Choose which database the app talks to: an online (hosted) one, or the local default.

Resolution order (see `resolve_database`):

1. ``ONLINE_DATABASE_URL`` — a full SQLAlchemy/libpq URL from a hosting provider
   (Supabase, Neon, RDS, Azure, ...). ``postgres://`` and ``postgresql://`` are rewritten to
   the installed driver (``postgresql+psycopg://``).
2. ``DB_HOST`` + ``DB_USER`` + ``DB_PASSWORD`` + ``DB_NAME`` (with optional ``DB_PORT`` and
   ``DB_ENGINE``) — the URL is built with ``URL.create`` so special characters in the
   password need no escaping.
3. Otherwise the existing local ``DATABASE_URL``, unchanged.

Online PostgreSQL connections get ``sslmode`` (default ``require``), ``sslrootcert`` and
``connect_timeout`` through ``connect_args`` unless the URL already carries them.

`select_database` adds the startup checks: an online database that cannot be reached is a
hard error (never a silent switch to a local file, which would lose data), while an
unreachable local server may fall back to a SQLite file in development.

Everything here except `check_connection` / `probe_connection` is free of I/O so it can be
tested as plain functions.
"""

from __future__ import annotations

import logging
import re
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any, Callable
from urllib.parse import quote, quote_plus

from sqlalchemy import create_engine, text
from sqlalchemy.engine import URL, make_url
from sqlalchemy.exc import ArgumentError
from sqlalchemy.pool import NullPool, StaticPool

if TYPE_CHECKING:  # pragma: no cover
    from app.config import Settings

logger = logging.getLogger("veytrix.database")

BACKEND_DIR = Path(__file__).resolve().parents[1]
SQLITE_FALLBACK_PATH = BACKEND_DIR / "local_veytrix.db"

MODE_ONLINE = "online"
MODE_LOCAL = "local"
MODE_SQLITE_FALLBACK = "local-sqlite-fallback"

SOURCE_ONLINE_URL = "ONLINE_DATABASE_URL"
SOURCE_ONLINE_PARTS = "DB_HOST/DB_PORT/DB_NAME/DB_USER/DB_PASSWORD"
SOURCE_LOCAL = "DATABASE_URL"
SOURCE_SQLITE_FALLBACK = "LOCAL_DB_FALLBACK"

# Bare scheme names from hosting providers -> the driver that is installed (or documented).
_URL_DRIVER_ALIASES = {
    "postgres": "postgresql+psycopg",
    "postgresql": "postgresql+psycopg",
    "mysql": "mysql+pymysql",  # PyMySQL is optional and not in requirements.txt
    "mariadb": "mariadb+pymysql",
}
# DB_ENGINE values -> SQLAlchemy driver names.
_ENGINE_DRIVERS = {
    "postgresql": "postgresql+psycopg",
    "postgres": "postgresql+psycopg",
    "mysql": "mysql+pymysql",
    "mariadb": "mariadb+pymysql",
}
SUPPORTED_BACKENDS = frozenset({"postgresql", "mysql", "mariadb", "sqlite"})
_MYSQL_BACKENDS = frozenset({"mysql", "mariadb"})
_DRIVER_PACKAGES = {"pymysql": "PyMySQL", "psycopg": "psycopg[binary]", "psycopg2": "psycopg2-binary"}


class DatabaseConfigError(RuntimeError):
    """The database settings are invalid, or the chosen online database is unreachable."""


# --------------------------------------------------------------------------- URL helpers


def normalize_url(raw: str | URL) -> URL:
    """Parse a URL and point bare ``postgres``/``postgresql``/``mysql`` schemes at a driver."""
    if isinstance(raw, str):
        _reject_unescaped_userinfo(raw.strip())
    try:
        url = make_url(raw.strip()) if isinstance(raw, str) else raw
    except ArgumentError as exc:
        raise DatabaseConfigError(
            "Could not parse the database URL. Expected something like "
            "postgresql://user:password@host:5432/dbname (percent-encode special characters "
            "in the password, or use the DB_* fields instead)."
        ) from exc
    alias = _URL_DRIVER_ALIASES.get(url.drivername.lower())
    if alias:
        url = url.set(drivername=alias)
    return url


def _reject_unescaped_userinfo(raw: str) -> None:
    """Refuse URLs whose password has an unescaped ``@``, ``/`` or ``#``.

    Such URLs parse "successfully" but split the password into the host or database name,
    which would then show up unmasked in logs and on the admin page.
    """
    _, sep, rest = raw.partition("://")
    if not sep:
        return
    before_query = rest.split("?", 1)[0]
    if "@" not in before_query:
        return
    userinfo = before_query[: before_query.rfind("@")]
    if any(ch in userinfo for ch in "@/#"):
        raise DatabaseConfigError(
            "The database URL's user name or password contains '@', '/' or '#'. "
            "Percent-encode them (@ -> %40, / -> %2F, # -> %23) or use the DB_HOST/DB_USER/"
            "DB_PASSWORD/DB_NAME fields instead, which need no escaping."
        )


def build_url_from_parts(
    *,
    engine: str | None,
    host: str,
    port: int | None,
    name: str,
    user: str,
    password: str | None,
) -> URL:
    """Build a URL from discrete fields; ``URL.create`` escapes special characters itself."""
    key = (engine or "postgresql").strip().lower()
    driver = _ENGINE_DRIVERS.get(key)
    if driver is None:
        raise DatabaseConfigError(
            f"Unsupported DB_ENGINE {engine!r}. Use 'postgresql' (default) or 'mysql'."
        )
    return URL.create(
        driver,
        username=user,
        password=password or None,
        host=host.strip(),
        port=port,
        database=name,
    )


def mask_url(url: str | URL) -> str:
    """Render a URL with the password replaced by ``***``."""
    try:
        parsed = make_url(url) if isinstance(url, str) else url
    except ArgumentError:
        return mask_secrets(str(url))
    return parsed.render_as_string(hide_password=True)


def mask_secrets(message: str, url: URL | None = None, passwords: tuple[str | None, ...] = ()) -> str:
    """Remove passwords from free text such as driver error messages."""
    secrets = {p for p in passwords if p}
    if url is not None and url.password:
        secrets.add(str(url.password))
    for secret in sorted(secrets, key=len, reverse=True):
        for variant in {secret, quote(secret, safe=""), quote_plus(secret)}:
            message = message.replace(variant, "***")
    # user:password@ inside any URL-looking text, and password=... in DSN-style text.
    message = re.sub(r"(://[^:/@\s]*:)[^@\s]+@", r"\1***@", message)
    message = re.sub(r"(password\s*=\s*)('[^']*'|\S+)", r"\1***", message, flags=re.IGNORECASE)
    return message


def _query_keys(url: URL) -> set[str]:
    return {key.lower() for key in url.query}


def online_connect_args(
    url: URL,
    *,
    sslmode: str | None,
    ssl_root_cert: str | None,
    connect_timeout: int | None,
) -> dict[str, Any]:
    """TLS + timeout options for a hosted database. Values already in the URL win."""
    keys = _query_keys(url)
    backend = url.get_backend_name()
    args: dict[str, Any] = {}
    if backend == "postgresql":
        if sslmode and "sslmode" not in keys:
            args["sslmode"] = sslmode
        if ssl_root_cert and "sslrootcert" not in keys:
            args["sslrootcert"] = ssl_root_cert
        if connect_timeout and "connect_timeout" not in keys:
            args["connect_timeout"] = int(connect_timeout)
    elif backend in _MYSQL_BACKENDS:
        if connect_timeout and "connect_timeout" not in keys:
            args["connect_timeout"] = int(connect_timeout)
        mode = (sslmode or "").strip().lower()
        has_ssl_in_url = any(key.startswith("ssl") for key in keys)
        if mode and mode not in {"disable", "allow", "prefer"} and not has_ssl_in_url:
            # PyMySQL: a CA file turns on verification; without one the link is encrypted only.
            ssl: dict[str, Any] = {"ca": ssl_root_cert} if ssl_root_cert else {}
            if mode != "verify-full":
                ssl["check_hostname"] = False
            args["ssl"] = ssl
    return args


def local_connect_args(url: URL) -> dict[str, Any]:
    if url.get_backend_name() == "sqlite":
        return {"check_same_thread": False}
    return {}


# ------------------------------------------------------------------------ resolution


@dataclass
class ResolvedDatabase:
    url: URL
    mode: str
    source: str
    connect_args: dict[str, Any] = field(default_factory=dict)
    fallback_reason: str | None = None

    @property
    def is_online(self) -> bool:
        return self.mode == MODE_ONLINE

    @property
    def backend(self) -> str:
        return self.url.get_backend_name()

    @property
    def driver(self) -> str:
        return self.url.get_driver_name()

    @property
    def is_sqlite(self) -> bool:
        return self.backend == "sqlite"

    @property
    def is_memory_sqlite(self) -> bool:
        return self.is_sqlite and self.url.database in (None, "", ":memory:")

    @property
    def display_url(self) -> str:
        return mask_url(self.url)

    @property
    def sslmode(self) -> str | None:
        value = self.connect_args.get("sslmode") or self.url.query.get("sslmode")
        if isinstance(value, tuple):
            value = value[0] if value else None
        return value


def _check_supported(url: URL, origin: str) -> None:
    backend = url.get_backend_name()
    if backend not in SUPPORTED_BACKENDS:
        raise DatabaseConfigError(
            f"{origin} uses the unsupported database type {backend!r}. "
            "Supported: postgresql (default), mysql (needs PyMySQL), sqlite."
        )


def resolve_database(settings: "Settings") -> ResolvedDatabase:
    """Pick the database from the settings, without touching the network."""
    online_url = (settings.online_database_url or "").strip()
    if online_url:
        url = normalize_url(online_url)
        _check_supported(url, SOURCE_ONLINE_URL)
        return ResolvedDatabase(
            url=url,
            mode=MODE_ONLINE,
            source=SOURCE_ONLINE_URL,
            connect_args=online_connect_args(
                url,
                sslmode=settings.db_sslmode,
                ssl_root_cert=settings.db_ssl_root_cert,
                connect_timeout=settings.db_connect_timeout,
            ),
        )

    parts = {
        "DB_HOST": settings.db_host,
        "DB_USER": settings.db_user,
        "DB_PASSWORD": settings.db_password,
        "DB_NAME": settings.db_name,
    }
    provided = [name for name, value in parts.items() if value]
    if provided:
        missing = [name for name, value in parts.items() if not value]
        if missing:
            # Someone meant to use an online database. Guessing "local" here could put
            # production data in the wrong place, so refuse instead.
            raise DatabaseConfigError(
                "Online database is only partly configured: "
                f"{', '.join(provided)} set but {', '.join(missing)} missing. Set all of "
                "DB_HOST, DB_USER, DB_PASSWORD and DB_NAME (or ONLINE_DATABASE_URL), or unset "
                "them to use the local database."
            )
        url = build_url_from_parts(
            engine=settings.db_engine,
            host=settings.db_host or "",
            port=settings.db_port,
            name=settings.db_name or "",
            user=settings.db_user or "",
            password=settings.db_password,
        )
        return ResolvedDatabase(
            url=url,
            mode=MODE_ONLINE,
            source=SOURCE_ONLINE_PARTS,
            connect_args=online_connect_args(
                url,
                sslmode=settings.db_sslmode,
                ssl_root_cert=settings.db_ssl_root_cert,
                connect_timeout=settings.db_connect_timeout,
            ),
        )

    url = make_url(settings.database_url)
    return ResolvedDatabase(
        url=url, mode=MODE_LOCAL, source=SOURCE_LOCAL, connect_args=local_connect_args(url)
    )


def sqlite_fallback_url(path: Path = SQLITE_FALLBACK_PATH) -> URL:
    return URL.create("sqlite", database=str(path))


ProbeFn = Callable[[URL, dict[str, Any], int], "str | None"]


def select_database(settings: "Settings", probe: ProbeFn | None = None) -> ResolvedDatabase:
    """Resolve the database and run the one-off startup reachability check.

    * Online credentials given: connect once; on failure raise `DatabaseConfigError`
      (password masked). There is deliberately no fallback in this case.
    * Local server URL and `LOCAL_DB_FALLBACK` effective (development only): connect once;
      if that fails, use the SQLite file at ``backend/local_veytrix.db``.
    * Otherwise (local SQLite, or fallback off): no check, behave exactly as before.
    """
    probe = probe or probe_connection
    resolved = resolve_database(settings)
    timeout = int(settings.db_connect_timeout or 10)

    if resolved.is_online:
        error = probe(resolved.url, resolved.connect_args, timeout)
        if error:
            error = mask_secrets(error, resolved.url)
            raise DatabaseConfigError(
                f"Could not connect to the online database {resolved.display_url} "
                f"(configured via {resolved.source}): {error}. Online credentials are set, so "
                "the app will not fall back to a local database (that would split your data). "
                "Check the host, credentials, SSL settings and network access, or remove the "
                "online settings to use the local database."
            )
        return resolved

    if resolved.is_sqlite or not settings.local_db_fallback_enabled:
        return resolved

    error = probe(resolved.url, resolved.connect_args, timeout)
    if error is None:
        return resolved

    error = mask_secrets(error, resolved.url)
    reason = f"local database {resolved.display_url} is unreachable ({error})"
    logger.warning(
        "Falling back to the SQLite file %s because the %s. Start it with "
        "`docker compose up -d db`, or set LOCAL_DB_FALLBACK=false to fail instead.",
        SQLITE_FALLBACK_PATH,
        reason,
    )
    fallback = sqlite_fallback_url()
    return ResolvedDatabase(
        url=fallback,
        mode=MODE_SQLITE_FALLBACK,
        source=SOURCE_SQLITE_FALLBACK,
        connect_args=local_connect_args(fallback),
        fallback_reason=reason,
    )


def engine_kwargs(resolved: ResolvedDatabase, settings: "Settings") -> dict[str, Any]:
    """Keyword arguments for `create_engine` for the resolved database."""
    kwargs: dict[str, Any] = {"pool_pre_ping": True}
    connect_args = dict(resolved.connect_args)
    if resolved.is_sqlite:
        connect_args.setdefault("check_same_thread", False)
        if resolved.is_memory_sqlite:
            kwargs["poolclass"] = StaticPool
    else:
        # Hosted databases and proxies drop idle connections; recycle before they do.
        kwargs["pool_recycle"] = settings.db_pool_recycle
        kwargs["pool_size"] = settings.db_pool_size
        kwargs["max_overflow"] = settings.db_max_overflow
    if connect_args:
        kwargs["connect_args"] = connect_args
    return kwargs


# --------------------------------------------------------------------- connectivity


@dataclass
class ConnectionCheck:
    ok: bool
    error: str | None = None
    server_version: str | None = None
    latency_ms: int | None = None


def describe_db_error(exc: BaseException, url: URL | None = None, passwords: tuple[str | None, ...] = ()) -> str:
    original = getattr(exc, "orig", None) or exc
    message = " ".join(str(original).split()) or type(original).__name__
    if isinstance(original, ImportError):
        module = getattr(original, "name", None) or ""
        package = _DRIVER_PACKAGES.get(module.split(".")[0], module)
        message = f"database driver not installed ({message}); install it with `pip install {package}`"
    else:
        message = f"{type(original).__name__}: {message}"
    return mask_secrets(message[:500], url, passwords)


def _with_timeout(url: URL, connect_args: dict[str, Any], timeout: int) -> dict[str, Any]:
    args = dict(connect_args)
    if url.get_backend_name() in {"postgresql", *_MYSQL_BACKENDS} and "connect_timeout" not in _query_keys(url):
        args.setdefault("connect_timeout", int(timeout))
    return args


def check_connection(url: URL, connect_args: dict[str, Any], timeout: int) -> ConnectionCheck:
    """Open one connection, run ``SELECT 1`` and close it. Never raises; errors are masked."""
    started = time.perf_counter()
    try:
        engine = create_engine(url, connect_args=_with_timeout(url, connect_args, timeout), poolclass=NullPool)
    except Exception as exc:  # noqa: BLE001 - unknown/missing driver, bad options
        return ConnectionCheck(ok=False, error=describe_db_error(exc, url))
    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
            info = conn.dialect.server_version_info
            version = ".".join(str(part) for part in info) if info else None
        return ConnectionCheck(
            ok=True,
            server_version=version,
            latency_ms=int((time.perf_counter() - started) * 1000),
        )
    except Exception as exc:  # noqa: BLE001
        return ConnectionCheck(ok=False, error=describe_db_error(exc, url))
    finally:
        engine.dispose()


def probe_connection(url: URL, connect_args: dict[str, Any], timeout: int) -> str | None:
    """Return ``None`` when the database answers, otherwise a masked error message."""
    return check_connection(url, connect_args, timeout).error
