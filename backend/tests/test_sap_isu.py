"""SAP IS-U integration (mock connector only, no network) and IS-U style processes."""

from __future__ import annotations

import json
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.models import (
    Bill,
    ConnectionType,
    Customer,
    ElectricityConnection,
    FieldWorkOrder,
    Meter,
    MeterReading,
    MeterReadingReason,
    Payment,
    SapIsuSyncJob,
    SapIsuSyncStatus,
    WorkOrderType,
)
from app.services.sap_isu import mapping as m
from app.services.sap_isu.client import (
    MockSapIsuClient,
    ODataSapIsuClient,
    SapIsuError,
    build_entity_sets,
    get_client,
    reset_mock_store,
    resolve_mode,
)
from app.services.sap_isu.service import enqueue_sync, process_outbox, retry_job

SECRET = "Sup3r-Secret-SAP-Pa55word"


# ------------------------------------------------------------------- fixtures


@pytest.fixture()
def sap_settings(monkeypatch: pytest.MonkeyPatch):  # type: ignore[no-untyped-def]
    settings = get_settings()
    monkeypatch.setattr(settings, "sap_isu_enabled", True)
    monkeypatch.setattr(settings, "sap_isu_mode", "mock")
    monkeypatch.setattr(settings, "sap_isu_max_attempts", 3)
    monkeypatch.setattr(settings, "sap_isu_retry_base_seconds", 60)
    reset_mock_store()
    return settings


def _naive(value: datetime) -> datetime:
    return value.replace(tzinfo=None) if value.tzinfo else value


def _create_chain(
    client: TestClient,
    headers: dict[str, str],
    *,
    email: str = "isu.customer@example.com",
    connection_type: str = "residential",
    initial: str = "1000.00",
) -> tuple[dict, dict, dict]:
    cust = client.post(
        "/api/v1/customers",
        headers=headers,
        json={
            "full_name": "Isabel Utility",
            "email": email,
            "phone": "+1-555-777-0001",
            "national_id": f"NID-{email}",
            "address": "12 Grid Lane",
            "city": "Northville",
            "postal_code": "10101",
        },
    )
    assert cust.status_code == 201, cust.text
    conn = client.post(
        "/api/v1/connections",
        headers=headers,
        json={
            "customer_id": cust.json()["id"],
            "connection_type": connection_type,
            "service_address": "12 Grid Lane, Northville",
            "feeder_zone": "North Substation - Feeder 02",
        },
    )
    assert conn.status_code == 201, conn.text
    meter = client.post(
        "/api/v1/meters",
        headers=headers,
        json={
            "connection_id": conn.json()["id"],
            "meter_type": "single_phase",
            "manufacturer": "Itron",
            "model_number": "ACE6000",
            "initial_reading_kwh": initial,
        },
    )
    assert meter.status_code == 201, meter.text
    return cust.json(), conn.json(), meter.json()


def _reading(client: TestClient, headers: dict[str, str], meter_id: int, period: str, day: str, value: str) -> dict:
    res = client.post(
        "/api/v1/meters/readings",
        headers=headers,
        json={"meter_id": meter_id, "billing_period": period, "reading_date": day, "current_reading_kwh": value},
    )
    assert res.status_code == 201, res.text
    return res.json()


# -------------------------------------------------------------------- mapping


def test_mapping_master_data(db_session: Session) -> None:
    conn = db_session.execute(
        select(ElectricityConnection).where(ElectricityConnection.connection_type == ConnectionType.commercial)
    ).scalars().first()
    customer = conn.customer

    category = m.infer_bp_category([c.connection_type for c in customer.connections])
    assert category == m.BP_CATEGORY_ORGANIZATION
    bp = m.map_business_partner(customer, bp_category=category, country="US")
    assert bp["BusinessPartnerCategory"] == "2"
    assert bp["OrganizationBPName1"] == customer.full_name[:40]
    assert bp["BusinessPartnerIDByExtSystem"] == customer.customer_code
    assert bp["to_BusinessPartnerAddress"][0]["Country"] == "US"
    assert customer.national_id is None or customer.national_id not in json.dumps(bp)

    person = m.map_business_partner(customer, bp_category=m.BP_CATEGORY_PERSON)
    assert person["LastName"] and "OrganizationBPName1" not in person
    assert "Country" not in person["to_BusinessPartnerAddress"][0]

    ca = m.map_contract_account(customer, business_partner_key="1000000001", company_code="1000")
    assert ca["BusinessPartner"] == "1000000001" and ca["CompanyCode"] == "1000"

    inst = m.map_installation(conn, premise_key="5000000001", division="01")
    assert inst["Division"] == "01"
    assert inst["RateCategory"] == conn.tariff_plan.code[:10]
    contract = m.map_contract(
        conn, contract_account_key="200000000001", installation_key="6000000001", division="01"
    )
    assert contract["MoveInDate"] and "MoveOutDate" not in contract
    assert m.map_premise(conn, connection_object_key="4000000001")["PremiseType"] == "02"

    meter = conn.meters[0]
    device = m.map_device(meter, installation_key="6000000001")
    assert device["SerialNumber"] == meter.meter_serial
    assert device["Registers"][0]["UnitOfMeasure"] == "KWH"


def test_mapping_transactions(db_session: Session) -> None:
    reading = db_session.execute(select(MeterReading)).scalars().first()
    mr = m.map_meter_reading(reading, device_key="800000000000000001", serial_number="MTR-1")
    assert mr["MeterReadingReason"] == "01"
    assert mr["MeterReadingResult"] == str(reading.current_reading_kwh)
    reading.reading_reason = MeterReadingReason.move_in
    assert m.map_meter_reading(reading, device_key="x", serial_number="s")["MeterReadingReason"] == "06"
    reading.reading_reason = MeterReadingReason.move_out
    assert m.map_meter_reading(reading, device_key="x", serial_number="s")["MeterReadingReason"] == "03"
    db_session.rollback()

    bill = db_session.execute(select(Bill)).scalars().first()
    doc = m.map_billing_document(bill, contract_account_key="CA", contract_key="CT", currency="USD")
    assert doc["ExternalReference"] == bill.invoice_number
    assert len(doc["Items"]) == len(bill.line_items) and doc["Items"][0]["ItemNumber"] == 1
    assert doc["TotalAmount"] == str(bill.total_amount)

    payment = db_session.execute(select(Payment)).scalars().first()
    pay = m.map_payment(
        payment,
        contract_account_key="CA",
        cleared_documents=[("300000000001", "INV-1", Decimal("10"))],
        currency="USD",
    )
    assert pay["ClearingItems"][0] == {
        "PrintDocument": "300000000001",
        "ExternalReference": "INV-1",
        "ClearedAmount": "10.00",
    }


# ------------------------------------------------------------- status & config


def test_disabled_by_default(client: TestClient, admin_headers: dict[str, str]) -> None:
    res = client.get("/api/v1/sap-isu/status", headers=admin_headers)
    assert res.status_code == 200
    data = res.json()
    assert data["enabled"] is False
    assert data["effective_mode"] == "mock"
    assert data["credentials_configured"] is False

    _, conn, _ = _create_chain(client, admin_headers)
    # Hooks do nothing while disabled, and sync actions are refused.
    assert client.get("/api/v1/sap-isu/sync-jobs", headers=admin_headers).json()["total"] == 0
    res = client.post(f"/api/v1/sap-isu/sync/connection/{conn['id']}", headers=admin_headers)
    assert res.status_code == 409


def test_odata_without_credentials_falls_back_and_never_leaks_password(
    client: TestClient, admin_headers: dict[str, str], sap_settings: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(sap_settings, "sap_isu_mode", "odata")
    monkeypatch.setattr(sap_settings, "sap_isu_base_url", "https://sap.example.invalid:44300/private/path")
    monkeypatch.setattr(sap_settings, "sap_isu_username", "RFC_ERP")
    monkeypatch.setattr(sap_settings, "sap_isu_password", SecretStr(""))
    monkeypatch.setattr(sap_settings, "sap_isu_client", "100")

    data = client.get("/api/v1/sap-isu/status", headers=admin_headers).json()
    assert data["configured_mode"] == "odata"
    assert data["effective_mode"] == "mock"
    assert "SAP_ISU_PASSWORD" in data["fallback_reason"]
    assert isinstance(get_client(sap_settings), MockSapIsuClient)

    monkeypatch.setattr(sap_settings, "sap_isu_password", SecretStr(SECRET))
    res = client.get("/api/v1/sap-isu/status", headers=admin_headers)
    data = res.json()
    assert data["effective_mode"] == "odata" and data["fallback_reason"] is None
    assert data["credentials_configured"] is True
    assert data["base_url_host"] == "sap.example.invalid"
    assert data["sap_client"] == "100"
    assert SECRET not in res.text and "RFC_ERP" not in res.text and "private/path" not in res.text
    assert SECRET not in repr(sap_settings)

    monkeypatch.setattr(sap_settings, "sap_isu_entity_set_overrides", "{not json")
    assert resolve_mode(sap_settings).effective_mode == "mock"
    monkeypatch.setattr(sap_settings, "sap_isu_mode", "rfc")
    assert "Unknown SAP_ISU_MODE" in resolve_mode(sap_settings).fallback_reason


# ------------------------------------------------------------ outbox & hooks


def test_hooks_queue_full_chain_and_process(
    client: TestClient, admin_headers: dict[str, str], sap_settings: Any, db_session: Session
) -> None:
    cust, conn, meter = _create_chain(client, admin_headers)
    reading = _reading(client, admin_headers, meter["id"], "2025-01", "2025-01-31", "1250.00")
    bill = client.post(
        "/api/v1/billing/generate", headers=admin_headers, json={"meter_reading_id": reading["id"]}
    )
    assert bill.status_code == 201, bill.text
    pay = client.post(
        "/api/v1/payments",
        headers=admin_headers,
        json={"customer_id": cust["id"], "amount": "10.00", "bill_id": bill.json()["id"], "payment_method": "cash"},
    )
    assert pay.status_code == 201, pay.text

    jobs = client.get("/api/v1/sap-isu/sync-jobs", headers=admin_headers).json()
    assert {j["entity_type"] for j in jobs["items"]} == {
        "customer", "connection", "meter", "meter_reading", "bill", "payment"
    }
    assert all(j["status"] == "pending" for j in jobs["items"])

    res = client.post("/api/v1/sap-isu/sync-jobs/process", headers=admin_headers)
    assert res.status_code == 200, res.text
    result = res.json()
    assert result["succeeded"] == 6 and result["effective_mode"] == "mock"

    links = client.get(
        "/api/v1/sap-isu/links", headers=admin_headers, params={"local_entity_type": "customer", "local_entity_id": cust["id"]}
    ).json()["items"]
    keys = {link["sap_object_type"]: link["sap_key"] for link in links}
    assert keys["BusinessPartner"] == str(1_000_000_000 + cust["id"])
    assert keys["ContractAccount"] == str(200_000_000_000 + cust["id"]).zfill(12)

    pay_job = db_session.execute(
        select(SapIsuSyncJob).where(SapIsuSyncJob.entity_type == "payment")
    ).scalar_one()
    clearing = pay_job.payload["PaymentDocument"]["ClearingItems"][0]
    assert clearing["PrintDocument"] == str(300_000_000_000 + bill.json()["id"])

    status = client.get("/api/v1/sap-isu/status", headers=admin_headers).json()
    assert status["queue_counts"]["success"] == 6
    assert status["last_successful_sync_at"] is not None

    # A manual re-sync updates the existing SAP objects (same keys) instead of creating new ones.
    res = client.post(
        f"/api/v1/sap-isu/sync/customer/{cust['id']}", headers=admin_headers, params={"process_now": True}
    )
    assert res.status_code == 202, res.text
    assert res.json()["job"]["status"] == "success"
    assert res.json()["job"]["sap_key"] == keys["BusinessPartner"]

    assert client.post("/api/v1/sap-isu/sync/bogus/1", headers=admin_headers).status_code == 422
    assert client.post("/api/v1/sap-isu/sync/customer/999999", headers=admin_headers).status_code == 404


def test_dependency_ordering_waits_for_parents(db_session: Session, sap_settings: Any) -> None:
    reading = db_session.execute(select(MeterReading).order_by(MeterReading.id)).scalars().first()
    job = enqueue_sync(db_session, "meter_reading", reading.id, include_parents=False)
    client = MockSapIsuClient()

    # The reading waits; its parents are queued and synced (parent-first) in the same run.
    first = process_outbox(db_session, client=client, settings=sap_settings)
    assert first["waiting"] == 1 and first["succeeded"] == 3
    assert job.status == SapIsuSyncStatus.waiting and "meter" in job.last_error
    assert job.attempts == 0
    parents = {j.entity_type for j in db_session.execute(select(SapIsuSyncJob)).scalars()}
    assert parents == {"customer", "connection", "meter", "meter_reading"}

    second = process_outbox(db_session, client=client, settings=sap_settings)
    assert second["succeeded"] == 1
    assert job.status == SapIsuSyncStatus.success
    order = [obj for obj, _ in client.calls]
    assert order.index(m.BUSINESS_PARTNER) < order.index(m.CONTRACT) < order.index(m.DEVICE)
    assert order[-1] == m.METER_READING_DOCUMENT
    assert job.payload[m.METER_READING_DOCUMENT]["DeviceID"] == MockSapIsuClient.key_for(m.DEVICE, reading.meter_id)

    # enqueue_sync queues missing parents up front, parents first.
    bill = db_session.execute(select(Bill).where(Bill.connection_id != reading.connection_id)).scalars().first()
    bill_job = enqueue_sync(db_session, "bill", bill.id)
    earlier = list(db_session.execute(select(SapIsuSyncJob).where(SapIsuSyncJob.id < bill_job.id, SapIsuSyncJob.status == SapIsuSyncStatus.pending)).scalars())
    assert {j.entity_type for j in earlier} == {"customer", "connection"}


def test_retry_backoff_then_dead_then_manual_retry(
    client: TestClient, admin_headers: dict[str, str], db_session: Session, sap_settings: Any
) -> None:
    customer = db_session.execute(select(Customer).order_by(Customer.id)).scalars().first()
    job = enqueue_sync(db_session, "customer", customer.id)
    flaky = MockSapIsuClient(fail_entities={("customer", customer.id): 10})
    t0 = datetime.now(timezone.utc) + timedelta(minutes=1)

    assert process_outbox(db_session, client=flaky, settings=sap_settings, now=t0)["failed"] == 1
    assert job.status == SapIsuSyncStatus.failed and job.attempts == 1
    assert _naive(job.next_attempt_at) == _naive(t0 + timedelta(seconds=60))
    assert "Simulated SAP outage" in job.last_error

    # Not due yet: nothing happens.
    assert process_outbox(db_session, client=flaky, settings=sap_settings, now=t0 + timedelta(seconds=30))["processed"] == 0

    t1 = t0 + timedelta(seconds=61)
    process_outbox(db_session, client=flaky, settings=sap_settings, now=t1)
    assert job.attempts == 2 and _naive(job.next_attempt_at) == _naive(t1 + timedelta(seconds=120))

    t2 = t1 + timedelta(seconds=121)
    assert process_outbox(db_session, client=flaky, settings=sap_settings, now=t2)["dead"] == 1
    assert job.status == SapIsuSyncStatus.dead and job.attempts == 3
    db_session.commit()

    res = client.post(f"/api/v1/sap-isu/sync-jobs/{job.id}/retry", headers=admin_headers)
    assert res.status_code == 200, res.text
    assert res.json()["status"] == "pending" and res.json()["attempts"] == 0
    res = client.post("/api/v1/sap-isu/sync-jobs/process", headers=admin_headers)
    assert res.json()["succeeded"] == 1
    db_session.refresh(job)
    assert job.status == SapIsuSyncStatus.success
    # A successful job cannot be retried.
    assert client.post(f"/api/v1/sap-isu/sync-jobs/{job.id}/retry", headers=admin_headers).status_code == 409


def test_non_retryable_error_is_dead_immediately(db_session: Session, sap_settings: Any) -> None:
    class RejectingClient(MockSapIsuClient):
        def upsert(self, object_type, payload, *, existing_key=None, local_ref=None):  # type: ignore[no-untyped-def]
            raise SapIsuError("BAPI error: postal code invalid", retryable=False, status_code=400)

    customer = db_session.execute(select(Customer)).scalars().first()
    job = enqueue_sync(db_session, "customer", customer.id)
    result = process_outbox(db_session, client=RejectingClient(), settings=sap_settings)
    assert result["dead"] == 1 and job.attempts == 1 and "postal code" in job.last_error
    with pytest.raises(ValueError):
        enqueue_sync(db_session, "meter", 1, operation="move_out")
    retry_job(db_session, job)
    assert job.status == SapIsuSyncStatus.pending


def test_sap_failure_never_breaks_main_request(
    client: TestClient, admin_headers: dict[str, str], sap_settings: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    def boom(*_args: Any, **_kwargs: Any) -> None:
        raise RuntimeError("queue unavailable")

    monkeypatch.setattr("app.services.sap_isu.service.enqueue_sync", boom)
    cust, conn, meter = _create_chain(client, admin_headers, email="still.works@example.com")
    assert cust["id"] and conn["id"] and meter["id"]
    assert client.get("/api/v1/sap-isu/sync-jobs", headers=admin_headers).json()["total"] == 0


# ------------------------------------------------------------- OData client


def _odata_handler(log: list[httpx.Request], *, reject_first_token: bool = False, fail_with: int | None = None):  # type: ignore[no-untyped-def]
    state = {"token_calls": 0, "rejected": False}

    def handler(request: httpx.Request) -> httpx.Response:
        log.append(request)
        if request.method == "GET":
            state["token_calls"] += 1
            return httpx.Response(200, headers={"x-csrf-token": f"tok-{state['token_calls']}"}, json={"d": {}})
        if reject_first_token and not state["rejected"]:
            state["rejected"] = True
            return httpx.Response(403, headers={"x-csrf-token": "Required"}, text="CSRF token validation failed")
        if fail_with is not None:
            return httpx.Response(
                fail_with, json={"error": {"code": "ISU/042", "message": {"lang": "en", "value": "Installation locked"}}}
            )
        if request.headers.get("x-http-method") == "MERGE":
            return httpx.Response(204)
        return httpx.Response(201, json={"d": {"BusinessPartner": "1000004711"}})

    return handler


def _odata_client(handler, **kwargs: Any) -> ODataSapIsuClient:  # type: ignore[no-untyped-def]
    return ODataSapIsuClient(
        base_url="https://sap.example.invalid",
        username="RFC_ERP",
        password=SECRET,
        sap_client="100",
        service_path="/sap/opu/odata/sap/ZISU_INTEGRATION_SRV",
        transport=httpx.MockTransport(handler),
        **kwargs,
    )


def test_odata_client_csrf_flow_create_and_update() -> None:
    log: list[httpx.Request] = []
    client = _odata_client(_odata_handler(log))
    key = client.upsert_business_partner({"LastName": "Utility"}, local_ref=("customer", 1))
    assert key == "1000004711"
    fetch, create = log
    assert fetch.method == "GET" and fetch.headers["x-csrf-token"] == "Fetch"
    assert fetch.url.params["sap-client"] == "100"
    assert create.method == "POST" and create.headers["x-csrf-token"] == "tok-1"
    assert create.url.path == "/sap/opu/odata/sap/ZISU_INTEGRATION_SRV/BusinessPartnerSet"
    assert create.headers["authorization"].startswith("Basic ")
    assert json.loads(create.content) == {"LastName": "Utility"}

    assert client.upsert_business_partner({"LastName": "U2"}, existing_key="1000004711") == "1000004711"
    update = log[-1]
    assert update.headers["x-http-method"] == "MERGE"
    assert update.url.path.endswith("/BusinessPartnerSet('1000004711')")
    assert len([r for r in log if r.method == "GET"]) == 1  # token reused
    client.close()


def test_odata_client_refetches_expired_csrf_token() -> None:
    log: list[httpx.Request] = []
    client = _odata_client(_odata_handler(log, reject_first_token=True))
    assert client.upsert(m.BUSINESS_PARTNER, {"LastName": "X"}, local_ref=("customer", 1)) == "1000004711"
    assert [r.method for r in log] == ["GET", "POST", "GET", "POST"]
    assert log[-1].headers["x-csrf-token"] == "tok-2"


def test_odata_client_error_mapping() -> None:
    client = _odata_client(_odata_handler([], fail_with=400))
    with pytest.raises(SapIsuError) as exc:
        client.upsert(m.INSTALLATION, {"Premise": "1"})
    assert exc.value.retryable is False and "Installation locked" in exc.value.message

    client = _odata_client(_odata_handler([], fail_with=503))
    with pytest.raises(SapIsuError) as exc:
        client.upsert(m.INSTALLATION, {"Premise": "1"})
    assert exc.value.retryable is True and exc.value.status_code == 503

    def unauthorized(request: httpx.Request) -> httpx.Response:
        return httpx.Response(401, text="Logon failed")

    with pytest.raises(SapIsuError) as exc:
        _odata_client(unauthorized).upsert(m.BUSINESS_PARTNER, {})
    assert exc.value.retryable is False and "401" in exc.value.message
    assert SECRET not in exc.value.message

    def timeout(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("timed out", request=request)

    with pytest.raises(SapIsuError) as exc:
        _odata_client(timeout, timeout_seconds=2).upsert(m.BUSINESS_PARTNER, {})
    assert exc.value.retryable is True and "timed out" in exc.value.message

    sets = build_entity_sets(
        "/sap/opu/odata/sap/ZISU", json.dumps({"BusinessPartner": "/sap/opu/odata/sap/API_BUSINESS_PARTNER/A_BusinessPartner"})
    )
    assert sets[m.BUSINESS_PARTNER].path == "/sap/opu/odata/sap/API_BUSINESS_PARTNER/A_BusinessPartner"
    assert sets[m.DEVICE].path == "/sap/opu/odata/sap/ZISU/DeviceSet"
    with pytest.raises(ValueError):
        build_entity_sets("/x", json.dumps({"NotAnObject": "/y"}))


# --------------------------------------------------------------- plausibility


def test_plausibility_flags_and_resolution(
    client: TestClient, admin_headers: dict[str, str], sap_settings: Any, db_session: Session
) -> None:
    _, _, meter = _create_chain(client, admin_headers, email="plaus@example.com")
    mid = meter["id"]
    first = _reading(client, admin_headers, mid, "2025-01", "2025-01-31", "1300.00")
    assert first["plausibility_status"] == "no_history"
    second = _reading(client, admin_headers, mid, "2025-02", "2025-03-02", "1600.00")  # 300 kWh / 30 days
    assert second["plausibility_status"] == "no_history"
    ok = _reading(client, admin_headers, mid, "2025-03", "2025-04-01", "1910.00")
    assert ok["plausibility_status"] == "plausible"

    spike = _reading(client, admin_headers, mid, "2025-04", "2025-05-01", "3500.00")  # ~1590 kWh vs ~305 expected
    assert spike["plausibility_status"] == "implausible"
    assert "above the upper limit" in spike["plausibility_reason"]

    listed = client.get("/api/v1/sap-isu/plausibility/implausible", headers=admin_headers).json()
    assert [c["meter_reading_id"] for c in listed["items"]] == [spike["id"]]
    assert Decimal(listed["items"][0]["expected_kwh"]) > 0

    # The implausible reading is held back from SAP until it is resolved.
    process_outbox(db_session, settings=sap_settings)
    db_session.commit()
    job = db_session.execute(
        select(SapIsuSyncJob).where(SapIsuSyncJob.entity_type == "meter_reading", SapIsuSyncJob.entity_id == spike["id"])
    ).scalar_one()
    assert job.status == SapIsuSyncStatus.waiting and "implausible" in job.last_error

    bad = client.post(
        f"/api/v1/sap-isu/plausibility/{spike['id']}/resolve",
        headers=admin_headers,
        json={"action": "correct", "corrected_reading_kwh": "1500.00"},
    )
    assert bad.status_code == 422  # below the previous register
    res = client.post(
        f"/api/v1/sap-isu/plausibility/{spike['id']}/resolve",
        headers=admin_headers,
        json={"action": "correct", "corrected_reading_kwh": "2210.00", "note": "Digit misread"},
    )
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["status"] == "corrected" and Decimal(body["original_reading_kwh"]) == Decimal("3500.00")
    assert Decimal(body["actual_kwh"]) == Decimal("300.00")
    db_session.expire_all()
    assert db_session.get(Meter, mid).last_reading_kwh == Decimal("2210.00")
    assert client.get("/api/v1/sap-isu/plausibility/implausible", headers=admin_headers).json()["total"] == 0

    process_outbox(db_session, settings=sap_settings)
    db_session.commit()
    db_session.refresh(job)
    assert job.status == SapIsuSyncStatus.success
    assert job.payload[m.METER_READING_DOCUMENT]["MeterReadingResult"] == "2210.00"

    zero = _reading(client, admin_headers, mid, "2025-05", "2025-05-31", "2210.00")
    assert zero["plausibility_status"] == "implausible"
    res = client.post(
        f"/api/v1/sap-isu/plausibility/{zero['id']}/resolve",
        headers=admin_headers,
        json={"action": "approve", "note": "Premise vacant in May"},
    )
    assert res.status_code == 200 and res.json()["status"] == "approved"
    again = client.post(
        f"/api/v1/sap-isu/plausibility/{zero['id']}/resolve", headers=admin_headers, json={"action": "approve"}
    )
    assert again.status_code == 409


# -------------------------------------------------------------------- dunning


def test_dunning_levels_idempotency_and_disconnection_order(
    client: TestClient, admin_headers: dict[str, str], billing_headers: dict[str, str], db_session: Session
) -> None:
    cust, conn, meter = _create_chain(client, admin_headers, email="dunning@example.com")
    reading = _reading(client, admin_headers, meter["id"], "2025-06", "2025-06-30", "1400.00")
    bill = client.post(
        "/api/v1/billing/generate",
        headers=admin_headers,
        json={"meter_reading_id": reading["id"], "issue_date": "2025-07-01", "due_days": 15},
    ).json()
    due = date.fromisoformat(bill["due_date"])

    def run(days: int) -> dict:
        res = client.post(
            "/api/v1/sap-isu/dunning/run", headers=billing_headers, json={"as_of_date": (due + timedelta(days=days)).isoformat()}
        )
        assert res.status_code == 200, res.text
        return res.json()

    def notices() -> list[dict]:
        return client.get(
            "/api/v1/sap-isu/dunning/notices", headers=admin_headers, params={"bill_id": bill["id"]}
        ).json()["items"]

    assert not [n for n in run(3)["notices"] if n["bill_id"] == bill["id"]]
    first = [n for n in run(8)["notices"] if n["bill_id"] == bill["id"]]
    assert [n["dunning_level"] for n in first] == [1]
    assert first[0]["level_label"] == "payment_reminder" and first[0]["invoice_number"] == bill["invoice_number"]
    assert not [n for n in run(9)["notices"] if n["bill_id"] == bill["id"]]  # idempotent per level
    assert [n["dunning_level"] for n in run(22)["notices"] if n["bill_id"] == bill["id"]] == [2]

    third = run(46)
    level3 = [n for n in third["notices"] if n["bill_id"] == bill["id"]]
    assert [n["dunning_level"] for n in level3] == [3] and level3[0]["work_order_id"]
    wo = db_session.get(FieldWorkOrder, level3[0]["work_order_id"])
    assert wo.request_type == WorkOrderType.disconnection and wo.connection_id == conn["id"]
    assert wo.work_order_number in third["work_orders_created"]
    assert sorted(n["dunning_level"] for n in notices()) == [1, 2, 3]

    # A second overdue bill on the same connection reuses the open disconnection order.
    reading2 = _reading(client, admin_headers, meter["id"], "2025-07", "2025-07-31", "1500.00")
    bill2 = client.post(
        "/api/v1/billing/generate",
        headers=admin_headers,
        json={"meter_reading_id": reading2["id"], "issue_date": "2025-07-01", "due_days": 15},
    ).json()
    later = run(60)
    n2 = [n for n in later["notices"] if n["bill_id"] == bill2["id"]]
    assert [n["dunning_level"] for n in n2] == [3] and n2[0]["work_order_id"] == wo.id
    open_orders = db_session.execute(
        select(FieldWorkOrder).where(
            FieldWorkOrder.connection_id == conn["id"], FieldWorkOrder.request_type == WorkOrderType.disconnection
        )
    ).scalars().all()
    assert len(open_orders) == 1

    pay = client.post(
        "/api/v1/payments",
        headers=admin_headers,
        json={"customer_id": cust["id"], "amount": bill["balance_due"], "bill_id": bill["id"], "payment_method": "cash"},
    )
    assert pay.status_code == 201, pay.text
    assert run(61)["cleared_notices"] >= 3
    assert {n["status"] for n in notices()} == {"cleared"}

    logs = client.get("/api/v1/audit-logs", headers=admin_headers, params={"action": "dunning.run"}).json()
    assert (logs["total"] if isinstance(logs, dict) else len(logs)) >= 1


# --------------------------------------------------------- move-in / move-out


def test_move_in_move_out_and_premise_reuse(
    client: TestClient, admin_headers: dict[str, str], sap_settings: Any, db_session: Session
) -> None:
    today = date.today()
    tenant = client.post(
        "/api/v1/customers",
        headers=admin_headers,
        json={"full_name": "Mona Mover", "email": "mona@example.com", "phone": "+1-555-111-2222",
              "address": "9 Elm St", "city": "Northville", "postal_code": "10101"},
    ).json()
    res = client.post(
        "/api/v1/sap-isu/move-in",
        headers=admin_headers,
        json={
            "customer_id": tenant["id"],
            "move_in_date": (today - timedelta(days=40)).isoformat(),
            "initial_reading_kwh": "500.00",
            "connection_type": "residential",
            "service_address": "9 Elm St, Apt 2",
            "feeder_zone": "North Substation - Feeder 02",
            "new_meter": {"meter_type": "single_phase", "manufacturer": "Itron", "model_number": "ACE6000"},
        },
    )
    assert res.status_code == 201, res.text
    moved_in = res.json()
    conn_id = moved_in["connection"]["id"]
    assert moved_in["connection"]["status"] == "active" and moved_in["sap_sync_queued"] is True
    assert moved_in["connection"]["active_meter_serial"] == moved_in["meter_serial"]
    mi_reading = db_session.get(MeterReading, moved_in["move_in_reading_id"])
    assert mi_reading.reading_reason == MeterReadingReason.move_in and mi_reading.is_billed
    assert mi_reading.consumption_kwh == Decimal("0.00")

    periodic_day = today - timedelta(days=10)
    _reading(client, admin_headers, moved_in["meter_id"], periodic_day.strftime("%Y-%m"), periodic_day.isoformat(), "800.00")

    assert client.post("/api/v1/sap-isu/sync-jobs/process", headers=admin_headers).json()["dead"] == 0

    res = client.post(
        "/api/v1/sap-isu/move-out",
        headers=admin_headers,
        json={"connection_id": conn_id, "move_out_date": (today - timedelta(days=1)).isoformat(),
              "final_reading_kwh": "900.00", "reason": "Relocating"},
    )
    assert res.status_code == 200, res.text
    out = res.json()
    assert out["status"] == "closed" and Decimal(out["consumption_kwh"]) == Decimal("100.00")
    assert out["plausibility_status"] == "plausible"
    assert out["final_billing_status"] == "billed" and out["final_invoice_number"]
    final_bill = db_session.get(Bill, out["final_bill_id"])
    assert final_bill.meter_reading_id == out["final_reading_id"]
    db_session.expire_all()
    meter = db_session.get(Meter, moved_in["meter_id"])
    assert meter.status.value == "in_stock" and meter.connection_id is None

    result = client.post("/api/v1/sap-isu/sync-jobs/process", headers=admin_headers).json()
    assert result["dead"] == 0 and result["waiting"] == 0
    move_out_job = db_session.execute(
        select(SapIsuSyncJob).where(SapIsuSyncJob.operation == "move_out", SapIsuSyncJob.entity_id == conn_id)
    ).scalar_one()
    assert move_out_job.status == SapIsuSyncStatus.success
    assert move_out_job.payload[m.CONTRACT]["MoveOutDate"] == (today - timedelta(days=1)).isoformat()

    # Closed connections cannot be moved out again.
    again = client.post(
        "/api/v1/sap-isu/move-out", headers=admin_headers,
        json={"connection_id": conn_id, "move_out_date": today.isoformat(), "final_reading_kwh": "900.00"},
    )
    assert again.status_code == 409

    # Next tenant moves into the vacated premise and takes over the meter in stock.
    nxt = client.post(
        "/api/v1/customers",
        headers=admin_headers,
        json={"full_name": "Nora Next", "email": "nora@example.com", "phone": "+1-555-333-4444",
              "address": "9 Elm St", "city": "Northville", "postal_code": "10101"},
    ).json()
    low = client.post(
        "/api/v1/sap-isu/move-in", headers=admin_headers,
        json={"customer_id": nxt["id"], "move_in_date": today.isoformat(), "initial_reading_kwh": "850.00",
              "premise_connection_id": conn_id},
    )
    assert low.status_code == 422  # below the meter's register
    res = client.post(
        "/api/v1/sap-isu/move-in", headers=admin_headers,
        json={"customer_id": nxt["id"], "move_in_date": today.isoformat(), "initial_reading_kwh": "905.00",
              "premise_connection_id": conn_id},
    )
    assert res.status_code == 201, res.text
    second = res.json()
    assert second["meter_id"] == moved_in["meter_id"]
    assert second["connection"]["service_address"] == "9 Elm St, Apt 2"
    assert second["connection"]["id"] != conn_id

    occupied = client.post(
        "/api/v1/sap-isu/move-in", headers=admin_headers,
        json={"customer_id": tenant["id"], "move_in_date": today.isoformat(), "initial_reading_kwh": "905.00",
              "premise_connection_id": second["connection"]["id"], "new_meter": {"manufacturer": "A", "model_number": "B"}},
    )
    assert occupied.status_code == 409
    future = client.post(
        "/api/v1/sap-isu/move-in", headers=admin_headers,
        json={"customer_id": tenant["id"], "move_in_date": (today + timedelta(days=3)).isoformat(),
              "initial_reading_kwh": "1", "connection_type": "residential", "service_address": "1 Future Rd",
              "feeder_zone": "Z1", "new_meter": {"manufacturer": "A", "model_number": "B"}},
    )
    assert future.status_code == 422

    # Without final billing the move-out reading is marked for final billing.
    res = client.post(
        "/api/v1/sap-isu/move-out", headers=admin_headers,
        json={"connection_id": second["connection"]["id"], "move_out_date": today.isoformat(),
              "final_reading_kwh": "910.00", "generate_final_bill": False},
    )
    assert res.status_code == 200, res.text
    assert res.json()["final_billing_status"] == "pending_final_billing"
    assert res.json()["final_bill_id"] is None
    reading = db_session.get(MeterReading, res.json()["final_reading_id"])
    db_session.refresh(reading)
    assert reading.reading_reason == MeterReadingReason.move_out and not reading.is_billed
    assert "final billing" in reading.notes


# ----------------------------------------------------------------------- RBAC


def test_rbac(
    client: TestClient,
    admin_headers: dict[str, str],
    billing_headers: dict[str, str],
    auditor_headers: dict[str, str],
    cashier_headers: dict[str, str],
    tech_headers: dict[str, str],
    customer_headers: dict[str, str],
) -> None:
    reads = [
        "/api/v1/sap-isu/status",
        "/api/v1/sap-isu/links",
        "/api/v1/sap-isu/sync-jobs",
        "/api/v1/sap-isu/dunning/notices",
        "/api/v1/sap-isu/plausibility/implausible",
    ]
    for headers in (admin_headers, billing_headers, auditor_headers):
        for path in reads:
            assert client.get(path, headers=headers).status_code == 200, path
    for headers in (cashier_headers, tech_headers, customer_headers):
        for path in reads:
            assert client.get(path, headers=headers).status_code == 403, path
    assert client.get("/api/v1/sap-isu/status").status_code == 401

    actions = [
        ("/api/v1/sap-isu/dunning/run", {}),
        ("/api/v1/sap-isu/sync-jobs/process", None),
        ("/api/v1/sap-isu/sync/customer/1", None),
        ("/api/v1/sap-isu/sync-jobs/1/retry", None),
        ("/api/v1/sap-isu/plausibility/1/resolve", {"action": "approve"}),
        ("/api/v1/sap-isu/move-in", {"customer_id": 1, "move_in_date": "2025-01-01", "initial_reading_kwh": "1"}),
        ("/api/v1/sap-isu/move-out", {"connection_id": 1, "move_out_date": "2025-01-01"}),
    ]
    for headers in (auditor_headers, cashier_headers, tech_headers, customer_headers):
        for path, body in actions:
            assert client.post(path, headers=headers, json=body).status_code == 403, path
    assert client.post("/api/v1/sap-isu/dunning/run", headers=billing_headers, json={}).status_code == 200
