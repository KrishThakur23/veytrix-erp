"""Regression tests for the security and correctness fixes from the code review."""

from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

PNG_BYTES = b"\x89PNG\r\n\x1a\n" + b"\x00" * 32


def _create_customer_work_order(client: TestClient, headers: dict[str, str]) -> dict:
    me = client.get("/api/v1/auth/me", headers=headers).json()
    res = client.post(
        "/api/v1/field-ops/work-orders",
        headers=headers,
        json={
            "customer_id": me["customer_id"],
            "request_type": "general_complaint",
            "priority": "medium",
            "title": "Flickering lights",
            "description": "Lights flicker every evening.",
        },
    )
    assert res.status_code == 201, res.text
    return res.json()


# --- Configuration -----------------------------------------------------------------


def test_production_refuses_default_jwt_secret_and_demo_seed() -> None:
    from app.config import INSECURE_DEV_JWT_SECRET, Settings

    with pytest.raises(ValidationError):
        Settings(environment="production", jwt_secret_key=INSECURE_DEV_JWT_SECRET, auto_seed_demo=False)
    with pytest.raises(ValidationError):
        Settings(environment="production", jwt_secret_key="x" * 48, auto_seed_demo=True)
    ok = Settings(environment="production", jwt_secret_key="x" * 48, auto_seed_demo=False)
    assert ok.is_production
    # Development keeps working with the defaults.
    assert not Settings(environment="development").is_production


# --- Authentication ----------------------------------------------------------------


def test_query_string_token_rejected_outside_event_stream(
    client: TestClient, admin_headers: dict[str, str]
) -> None:
    token = admin_headers["Authorization"].split(" ", 1)[1]
    assert client.get(f"/api/v1/auth/me?token={token}").status_code == 401
    assert client.get("/api/v1/auth/me", headers=admin_headers).status_code == 200


def test_login_is_throttled_after_repeated_failures(client: TestClient) -> None:
    for _ in range(10):
        res = client.post(
            "/api/v1/auth/login", json={"email": "admin@veytrix.local", "password": "wrong-password"}
        )
        assert res.status_code == 401
    blocked = client.post(
        "/api/v1/auth/login", json={"email": "admin@veytrix.local", "password": "Veytrix2026!"}
    )
    assert blocked.status_code == 429
    # Other accounts are not affected.
    other = client.post(
        "/api/v1/auth/login", json={"email": "billing@veytrix.local", "password": "Veytrix2026!"}
    )
    assert other.status_code == 200


def test_admin_cannot_lock_themselves_out(client: TestClient, admin_headers: dict[str, str]) -> None:
    me = client.get("/api/v1/auth/me", headers=admin_headers).json()
    res = client.patch(f"/api/v1/users/{me['id']}", headers=admin_headers, json={"is_active": False})
    assert res.status_code == 409
    res = client.patch(f"/api/v1/users/{me['id']}", headers=admin_headers, json={"role": "auditor"})
    assert res.status_code == 409


def test_staff_user_cannot_be_linked_to_customer(client: TestClient, admin_headers: dict[str, str]) -> None:
    res = client.post(
        "/api/v1/users",
        headers=admin_headers,
        json={
            "email": "new.cashier@veytrix.local",
            "full_name": "New Cashier",
            "password": "Strong-Pass-1",
            "role": "cashier",
            "customer_id": 1,
        },
    )
    assert res.status_code == 422


# --- Field operations photos -------------------------------------------------------


def test_photo_upload_rejects_non_images(
    client: TestClient, customer_headers: dict[str, str], admin_headers: dict[str, str]
) -> None:
    wo = _create_customer_work_order(client, customer_headers)
    for name, body in [("notes.txt", b"hello"), ("fake.png", b"<script>alert(1)</script>")]:
        res = client.post(
            f"/api/v1/field-ops/work-orders/{wo['id']}/photos",
            headers=admin_headers,
            files={"file": (name, body, "image/png")},
        )
        assert res.status_code == 422, name


def test_uploaded_photos_require_login_and_ownership(
    client: TestClient,
    customer_headers: dict[str, str],
    other_customer_headers: dict[str, str],
    admin_headers: dict[str, str],
) -> None:
    wo = _create_customer_work_order(client, customer_headers)
    up = client.post(
        f"/api/v1/field-ops/work-orders/{wo['id']}/photos",
        headers=admin_headers,
        files={"file": ("seal.png", PNG_BYTES, "image/png")},
    )
    assert up.status_code == 200, up.text
    url = up.json()["photo_urls"][-1]

    assert client.get(url).status_code == 401
    assert client.get(url, headers=other_customer_headers).status_code == 403
    owner = client.get(url, headers=customer_headers)
    assert owner.status_code == 200
    assert owner.headers["content-type"] == "image/png"
    assert client.get(url, headers=admin_headers).status_code == 200


def test_photo_urls_cannot_be_set_to_arbitrary_links(
    client: TestClient, customer_headers: dict[str, str], admin_headers: dict[str, str]
) -> None:
    wo = _create_customer_work_order(client, customer_headers)
    res = client.patch(
        f"/api/v1/field-ops/work-orders/{wo['id']}",
        headers=admin_headers,
        json={"photo_urls": ["https://evil.example/phish"]},
    )
    assert res.status_code == 422


def test_customer_cannot_attach_someone_elses_meter(
    client: TestClient, customer_headers: dict[str, str], db_session
) -> None:
    from sqlalchemy import select

    from app.models import ElectricityConnection, Meter

    me = client.get("/api/v1/auth/me", headers=customer_headers).json()
    foreign = db_session.execute(
        select(Meter)
        .join(ElectricityConnection, Meter.connection_id == ElectricityConnection.id)
        .where(ElectricityConnection.customer_id != me["customer_id"])
        .limit(1)
    ).scalar_one()
    res = client.post(
        "/api/v1/field-ops/work-orders",
        headers=customer_headers,
        json={
            "customer_id": me["customer_id"],
            "meter_id": foreign.id,
            "request_type": "faulty_meter",
            "title": "Meter issue",
            "description": "Please check this meter.",
        },
    )
    assert res.status_code == 404


# --- Payments ----------------------------------------------------------------------


def test_customer_cannot_self_record_cash_payment(
    client: TestClient, customer_headers: dict[str, str]
) -> None:
    me = client.get("/api/v1/auth/me", headers=customer_headers).json()
    base = {"customer_id": me["customer_id"], "amount": "10.00", "reference_number": "REF-1"}
    for method in ("cash", "check"):
        res = client.post("/api/v1/payments", headers=customer_headers, json={**base, "payment_method": method})
        assert res.status_code == 422, method
    missing_ref = client.post(
        "/api/v1/payments",
        headers=customer_headers,
        json={"customer_id": me["customer_id"], "amount": "10.00", "payment_method": "online_upi"},
    )
    assert missing_ref.status_code == 422


# --- Live events -------------------------------------------------------------------


def test_live_events_are_filtered_for_customers() -> None:
    from app.models import User, UserRole
    from app.routers.jobs import _visible_to

    own = json.dumps({"type": "payment_recorded", "data": {"customer_id": 2}})
    other = json.dumps({"type": "payment_recorded", "data": {"customer_id": 3}})
    staff_only = json.dumps({"type": "billing_job_progress", "data": {"job_id": 1}})

    customer = User(role=UserRole.customer, customer_id=2)
    cashier = User(role=UserRole.cashier)
    assert _visible_to(customer, own)
    assert not _visible_to(customer, other)
    assert not _visible_to(customer, staff_only)
    assert _visible_to(cashier, other) and _visible_to(cashier, staff_only)


# --- Metrics -----------------------------------------------------------------------


def test_metrics_use_route_templates_not_raw_ids(client: TestClient, admin_headers: dict[str, str]) -> None:
    client.get("/api/v1/billing/bills/999999", headers=admin_headers)
    text = client.get("/metrics").text
    assert "/api/v1/billing/bills/999999" not in text
    assert "/api/v1/billing/bills/{bill_id}" in text
