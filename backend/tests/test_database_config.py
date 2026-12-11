"""Online vs. local database selection, fallback rules, and the /system database endpoints.

Resolution is tested through the pure functions in app.db_config with an injected probe,
so no module reloads and no network connections are needed.
"""

from __future__ import annotations

from typing import Any

import pytest
from sqlalchemy.engine import URL
from sqlalchemy.pool import StaticPool

from app.config import Settings
from app.db_config import (
    MODE_LOCAL,
    MODE_ONLINE,
    MODE_SQLITE_FALLBACK,
    SQLITE_FALLBACK_PATH,
    DatabaseConfigError,
    build_url_from_parts,
    engine_kwargs,
    mask_secrets,
    mask_url,
    normalize_url,
    resolve_database,
    select_database,
)

LOCAL_PG = "postgresql+psycopg://erp_user:erp_password@localhost:5432/electricity_erp"
ONLINE_PASSWORD = "s3cr3t-P@ss/w:rd#1"


def make_settings(**overrides: Any) -> Settings:
    base: dict[str, Any] = {
        "database_url": LOCAL_PG,
        "environment": "development",
        "online_database_url": None,
        "db_host": None,
        "db_user": None,
        "db_password": None,
        "db_name": None,
        "db_port": None,
    }
    base.update(overrides)
    return Settings(_env_file=None, **base)


class ProbeRecorder:
    def __init__(self, error: str | None = None) -> None:
        self.error = error
        self.calls: list[tuple[URL, dict[str, Any], int]] = []

    def __call__(self, url: URL, connect_args: dict[str, Any], timeout: int) -> str | None:
        self.calls.append((url, connect_args, timeout))
        return self.error


# ----------------------------------------------------------------------- resolution


def test_local_database_url_used_unchanged_without_online_credentials() -> None:
    resolved = resolve_database(make_settings())
    assert resolved.mode == MODE_LOCAL
    assert resolved.source == "DATABASE_URL"
    assert resolved.url.render_as_string(hide_password=False) == LOCAL_PG
    assert resolved.connect_args == {}  # no sslmode etc. forced onto the local database


def test_online_url_wins_over_discrete_fields_and_local() -> None:
    resolved = resolve_database(
        make_settings(
            online_database_url="postgresql://u:pw@url-host.example.com:5432/app",
            db_host="fields-host.example.com",
            db_user="x",
            db_password="y",
            db_name="z",
        )
    )
    assert resolved.mode == MODE_ONLINE
    assert resolved.source == "ONLINE_DATABASE_URL"
    assert resolved.url.host == "url-host.example.com"


def test_discrete_fields_used_when_all_present() -> None:
    resolved = resolve_database(
        make_settings(
            db_host="db.example.com", db_port=6543, db_user="app", db_password="pw", db_name="erp"
        )
    )
    assert resolved.mode == MODE_ONLINE
    assert resolved.url.drivername == "postgresql+psycopg"
    assert (resolved.url.host, resolved.url.port, resolved.url.database) == ("db.example.com", 6543, "erp")


def test_partial_discrete_fields_are_an_error_not_a_silent_local_fallback() -> None:
    with pytest.raises(DatabaseConfigError) as excinfo:
        resolve_database(make_settings(db_host="db.example.com", db_user="app"))
    message = str(excinfo.value)
    assert "DB_PASSWORD" in message and "DB_NAME" in message


def test_blank_env_values_count_as_unset(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ONLINE_DATABASE_URL", "")
    monkeypatch.setenv("DB_HOST", "  ")
    monkeypatch.setenv("DB_PORT", "")
    settings = Settings(_env_file=None, database_url=LOCAL_PG)
    assert settings.online_database_url is None and settings.db_host is None
    assert resolve_database(settings).mode == MODE_LOCAL


@pytest.mark.parametrize(
    ("raw", "expected_driver"),
    [
        ("postgres://u:p@h.example.com/db", "postgresql+psycopg"),
        ("postgresql://u:p@h.example.com/db", "postgresql+psycopg"),
        ("postgresql+psycopg://u:p@h.example.com/db", "postgresql+psycopg"),
        ("mysql://u:p@h.example.com/db", "mysql+pymysql"),
    ],
)
def test_provider_urls_are_normalised_to_installed_driver(raw: str, expected_driver: str) -> None:
    assert normalize_url(raw).drivername == expected_driver


def test_unescaped_at_sign_in_url_password_is_rejected() -> None:
    with pytest.raises(DatabaseConfigError) as excinfo:
        normalize_url("postgresql://user:p@ss@h.example.com/db")
    assert "ss@h" not in str(excinfo.value)


def test_password_special_characters_are_escaped_and_masked() -> None:
    url = build_url_from_parts(
        engine="postgresql", host="h.example.com", port=5432, name="erp", user="app", password=ONLINE_PASSWORD
    )
    rendered = url.render_as_string(hide_password=False)
    assert ONLINE_PASSWORD not in rendered  # escaped in the URL text ...
    assert normalize_url(rendered).password == ONLINE_PASSWORD  # ... and round-trips
    masked = mask_url(url)
    assert masked == "postgresql+psycopg://app:***@h.example.com:5432/erp"


def test_mask_secrets_removes_passwords_from_error_text() -> None:
    url = build_url_from_parts(
        engine="postgresql", host="h", port=None, name="d", user="u", password=ONLINE_PASSWORD
    )
    text = (
        f"failed for {url.render_as_string(hide_password=False)} "
        f"password={ONLINE_PASSWORD} raw {ONLINE_PASSWORD}"
    )
    cleaned = mask_secrets(text, url)
    assert ONLINE_PASSWORD not in cleaned
    assert "s3cr3t" not in cleaned


def test_unsupported_db_engine_rejected() -> None:
    with pytest.raises(DatabaseConfigError):
        build_url_from_parts(engine="oracle", host="h", port=None, name="d", user="u", password="p")


def test_sslmode_and_timeout_applied_for_online_postgres() -> None:
    resolved = resolve_database(
        make_settings(
            online_database_url="postgres://u:p@h.example.com/db",
            db_ssl_root_cert="/etc/ssl/ca.pem",
            db_connect_timeout=7,
        )
    )
    assert resolved.connect_args == {
        "sslmode": "require",
        "sslrootcert": "/etc/ssl/ca.pem",
        "connect_timeout": 7,
    }
    assert resolved.sslmode == "require"


def test_sslmode_in_url_is_not_overridden() -> None:
    resolved = resolve_database(
        make_settings(online_database_url="postgresql://u:p@h.example.com/db?sslmode=verify-full")
    )
    assert "sslmode" not in resolved.connect_args
    assert resolved.sslmode == "verify-full"


def test_online_engine_gets_pool_settings() -> None:
    settings = make_settings(online_database_url="postgresql://u:p@h.example.com/db", db_pool_size=3)
    kwargs = engine_kwargs(resolve_database(settings), settings)
    assert kwargs["pool_pre_ping"] is True
    assert kwargs["pool_recycle"] == 1800
    assert kwargs["pool_size"] == 3
    assert kwargs["connect_args"]["sslmode"] == "require"


def test_in_memory_sqlite_keeps_static_pool() -> None:
    settings = make_settings(database_url="sqlite://")
    kwargs = engine_kwargs(resolve_database(settings), settings)
    assert kwargs["poolclass"] is StaticPool
    assert kwargs["connect_args"] == {"check_same_thread": False}
    assert "pool_size" not in kwargs


# ------------------------------------------------------------------- startup checks


def test_fallback_to_sqlite_when_local_unreachable_and_no_online_credentials() -> None:
    probe = ProbeRecorder(error="OperationalError: connection refused")
    resolved = select_database(make_settings(), probe=probe)
    assert len(probe.calls) == 1
    assert resolved.mode == MODE_SQLITE_FALLBACK
    assert resolved.url.get_backend_name() == "sqlite"
    assert resolved.url.database == str(SQLITE_FALLBACK_PATH)
    assert "erp_password" not in (resolved.fallback_reason or "")


def test_reachable_local_database_is_used() -> None:
    probe = ProbeRecorder(error=None)
    resolved = select_database(make_settings(), probe=probe)
    assert resolved.mode == MODE_LOCAL
    assert len(probe.calls) == 1


def test_no_fallback_in_production() -> None:
    probe = ProbeRecorder(error="unreachable")
    settings = make_settings(
        environment="production",
        jwt_secret_key="x" * 40,
        auto_seed_demo=False,
        local_db_fallback=True,
    )
    assert settings.local_db_fallback_enabled is False
    resolved = select_database(settings, probe=probe)
    assert resolved.mode == MODE_LOCAL
    assert probe.calls == []  # behaves exactly as before: no probe, no switch


def test_no_fallback_when_disabled() -> None:
    probe = ProbeRecorder(error="unreachable")
    resolved = select_database(make_settings(local_db_fallback=False), probe=probe)
    assert resolved.mode == MODE_LOCAL
    assert probe.calls == []


def test_local_sqlite_is_never_probed() -> None:
    probe = ProbeRecorder(error="should not be called")
    resolved = select_database(make_settings(database_url="sqlite://"), probe=probe)
    assert resolved.mode == MODE_LOCAL
    assert probe.calls == []


def test_online_failure_raises_with_masked_password_and_no_fallback() -> None:
    probe = ProbeRecorder(error=f"OperationalError: auth failed password={ONLINE_PASSWORD}")
    settings = make_settings(
        db_host="db.example.com", db_user="app", db_password=ONLINE_PASSWORD, db_name="erp"
    )
    with pytest.raises(DatabaseConfigError) as excinfo:
        select_database(settings, probe=probe)
    message = str(excinfo.value)
    assert "db.example.com" in message
    assert "***" in message
    assert "s3cr3t" not in message
    # The probe ran against the online database, with TLS required.
    url, connect_args, _timeout = probe.calls[0]
    assert url.host == "db.example.com"
    assert connect_args["sslmode"] == "require"


def test_online_success_is_used() -> None:
    probe = ProbeRecorder(error=None)
    resolved = select_database(
        make_settings(online_database_url="postgresql://u:p@h.example.com/db"), probe=probe
    )
    assert resolved.mode == MODE_ONLINE


# ------------------------------------------------------------------------ endpoints


@pytest.fixture(autouse=True)
def _reset_test_throttle() -> None:
    from app.routers.system import reset_database_test_throttle

    reset_database_test_throttle()


def test_database_info_rbac(client, admin_headers, auditor_headers, billing_headers, customer_headers) -> None:  # type: ignore[no-untyped-def]
    assert client.get("/api/v1/system/database").status_code == 401
    assert client.get("/api/v1/system/database", headers=billing_headers).status_code == 403
    assert client.get("/api/v1/system/database", headers=customer_headers).status_code == 403
    assert client.get("/api/v1/system/database", headers=auditor_headers).status_code == 200

    res = client.get("/api/v1/system/database", headers=admin_headers)
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["mode"] == "local"
    assert body["backend"] == "sqlite"
    assert body["display_url"] == "sqlite://"
    assert body["server_version"].startswith("sqlite ")
    assert body["online_configured"] is False


def test_database_info_never_leaks_password(client, admin_headers, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    from app.db_config import ResolvedDatabase, online_connect_args
    from app.routers import system

    url = build_url_from_parts(
        engine="postgresql", host="db.example.com", port=5432, name="erp", user="app", password=ONLINE_PASSWORD
    )
    fake = ResolvedDatabase(
        url=url,
        mode=MODE_ONLINE,
        source="DB_HOST/DB_PORT/DB_NAME/DB_USER/DB_PASSWORD",
        connect_args=online_connect_args(url, sslmode="require", ssl_root_cert=None, connect_timeout=5),
    )
    monkeypatch.setattr(system, "database_info", fake)
    res = client.get("/api/v1/system/database", headers=admin_headers)
    assert res.status_code == 200
    assert "s3cr3t" not in res.text
    body = res.json()
    assert body["mode"] == "online"
    assert body["sslmode"] == "require"
    assert body["display_url"] == "postgresql+psycopg://app:***@db.example.com:5432/erp"


def test_database_test_requires_admin(client, auditor_headers, billing_headers) -> None:  # type: ignore[no-untyped-def]
    payload = {"url": "sqlite://"}
    assert client.post("/api/v1/system/database/test", json=payload).status_code == 401
    assert client.post("/api/v1/system/database/test", json=payload, headers=auditor_headers).status_code == 403
    assert client.post("/api/v1/system/database/test", json=payload, headers=billing_headers).status_code == 403


def test_database_test_sqlite_succeeds_and_is_audited(client, admin_headers) -> None:  # type: ignore[no-untyped-def]
    res = client.post("/api/v1/system/database/test", json={"url": "sqlite://"}, headers=admin_headers)
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["ok"] is True
    assert body["error"] is None
    assert body["server_version"]
    assert "not saved" in body["message"]

    logs = client.get(
        "/api/v1/audit-logs", params={"action": "system.database_test"}, headers=admin_headers
    ).json()
    assert logs["total"] == 1
    assert logs["items"][0]["after_state"]["ok"] is True


def test_database_test_bad_url_fails_with_masked_error(client, admin_headers) -> None:  # type: ignore[no-untyped-def]
    # Port 1 on localhost: refused immediately, no external network involved.
    url = f"postgresql://app:{ONLINE_PASSWORD.replace('@', '%40').replace('/', '%2F').replace('#', '%23')}@127.0.0.1:1/erp"
    res = client.post(
        "/api/v1/system/database/test",
        json={"url": url, "sslmode": "disable", "connect_timeout": 2},
        headers=admin_headers,
    )
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["ok"] is False
    assert body["error"]
    assert "s3cr3t" not in res.text
    assert body["display_url"] == "postgresql+psycopg://app:***@127.0.0.1:1/erp"

    logs = client.get(
        "/api/v1/audit-logs", params={"action": "system.database_test"}, headers=admin_headers
    ).json()
    assert "s3cr3t" not in str(logs)
    assert logs["items"][0]["after_state"]["ok"] is False


def test_database_test_discrete_fields_and_validation(client, admin_headers) -> None:  # type: ignore[no-untyped-def]
    res = client.post(
        "/api/v1/system/database/test",
        json={
            "host": "127.0.0.1",
            "port": 1,
            "name": "erp",
            "user": "app",
            "password": ONLINE_PASSWORD,
            "sslmode": "disable",
            "connect_timeout": 2,
        },
        headers=admin_headers,
    )
    assert res.status_code == 200, res.text
    assert res.json()["ok"] is False
    assert "s3cr3t" not in res.text

    missing = client.post("/api/v1/system/database/test", json={"host": "h"}, headers=admin_headers)
    assert missing.status_code == 422
    sqlite_file = client.post(
        "/api/v1/system/database/test", json={"url": "sqlite:////tmp/x.db"}, headers=admin_headers
    )
    assert sqlite_file.status_code == 422
    bad_ssl = client.post(
        "/api/v1/system/database/test",
        json={"url": "postgresql://u:p@h/d", "sslmode": "sometimes"},
        headers=admin_headers,
    )
    assert bad_ssl.status_code == 422
    unescaped = client.post(
        "/api/v1/system/database/test",
        json={"url": "postgresql://u:p@ss@h/d"},
        headers=admin_headers,
    )
    assert unescaped.status_code == 422
    assert "ss@h" not in unescaped.text


def test_database_test_is_rate_limited(client, admin_headers) -> None:  # type: ignore[no-untyped-def]
    from app.routers.system import TEST_MAX_PER_WINDOW

    for _ in range(TEST_MAX_PER_WINDOW):
        assert client.post(
            "/api/v1/system/database/test", json={"url": "sqlite://"}, headers=admin_headers
        ).status_code == 200
    res = client.post("/api/v1/system/database/test", json={"url": "sqlite://"}, headers=admin_headers)
    assert res.status_code == 429
