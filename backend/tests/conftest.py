from __future__ import annotations

import os
import tempfile
from collections.abc import Generator

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

os.environ["AUTO_SEED_DEMO"] = "false"
os.environ["DATABASE_URL"] = "sqlite://"
os.environ["CELERY_ALWAYS_EAGER"] = "true"
os.environ["ENVIRONMENT"] = "development"
# Never let a developer's .env point the test run at an online database.
for _online_var in ("ONLINE_DATABASE_URL", "DB_HOST", "DB_USER", "DB_PASSWORD", "DB_NAME"):
    os.environ[_online_var] = ""
# Keep uploaded test photos out of the real backend/uploads folder.
os.environ["UPLOADS_DIR"] = tempfile.mkdtemp(prefix="veytrix-test-uploads-")

from app.database import Base, get_db  # noqa: E402
from app.main import app  # noqa: E402
from app.seed import seed_demo_data  # noqa: E402


@pytest.fixture()
def db_session() -> Generator[Session, None, None]:
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )

    @event.listens_for(engine, "connect")
    def _enable_fk(dbapi_conn, _conn_record):  # type: ignore[no-untyped-def]
        cursor = dbapi_conn.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

    Base.metadata.create_all(bind=engine)
    TestingSession = sessionmaker(bind=engine, autocommit=False, autoflush=False)
    session = TestingSession()
    seed_demo_data(session)
    try:
        yield session
    finally:
        session.close()
        Base.metadata.drop_all(bind=engine)
        engine.dispose()


@pytest.fixture()
def client(db_session: Session) -> Generator[TestClient, None, None]:
    from app.routers.auth import reset_login_throttle

    reset_login_throttle()

    def _override_get_db() -> Generator[Session, None, None]:
        yield db_session

    app.dependency_overrides[get_db] = _override_get_db
    with TestClient(app) as test_client:
        yield test_client
    app.dependency_overrides.clear()


def _login_headers(client: TestClient, email: str, password: str = "Veytrix2026!") -> dict[str, str]:
    res = client.post("/api/v1/auth/login", json={"email": email, "password": password})
    assert res.status_code == 200, res.text
    token = res.json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture()
def admin_headers(client: TestClient) -> dict[str, str]:
    return _login_headers(client, "admin@veytrix.local")


@pytest.fixture()
def billing_headers(client: TestClient) -> dict[str, str]:
    return _login_headers(client, "billing@veytrix.local")


@pytest.fixture()
def tech_headers(client: TestClient) -> dict[str, str]:
    return _login_headers(client, "tech@veytrix.local")


@pytest.fixture()
def cashier_headers(client: TestClient) -> dict[str, str]:
    return _login_headers(client, "cashier@veytrix.local")


@pytest.fixture()
def auditor_headers(client: TestClient) -> dict[str, str]:
    return _login_headers(client, "auditor@veytrix.local")


@pytest.fixture()
def customer_headers(client: TestClient) -> dict[str, str]:
    return _login_headers(client, "elena.rostova@example.com")


@pytest.fixture()
def other_customer_headers(client: TestClient) -> dict[str, str]:
    return _login_headers(client, "aarav.mehta@example.com")
