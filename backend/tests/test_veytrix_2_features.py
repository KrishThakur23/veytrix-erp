from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

from fastapi.testclient import TestClient


def test_rbac_permissions_and_customer_isolation(
    client: TestClient,
    admin_headers: dict[str, str],
    auditor_headers: dict[str, str],
    cashier_headers: dict[str, str],
    tech_headers: dict[str, str],
    billing_headers: dict[str, str],
    customer_headers: dict[str, str],
) -> None:
    # Unauthenticated request fails with 401
    assert client.get("/api/v1/customers").status_code == 401

    # Auditor can read everything + audit logs, but CANNOT mutate anything
    assert client.get("/api/v1/audit-logs", headers=auditor_headers).status_code == 200
    assert client.get("/api/v1/customers", headers=auditor_headers).status_code == 200
    assert (
        client.post(
            "/api/v1/customers",
            headers=auditor_headers,
            json={
                "full_name": "Blocked",
                "email": "blocked@example.com",
                "phone": "123456",
                "address": "1 Way",
                "city": "City",
                "postal_code": "10001",
            },
        ).status_code
        == 403
    )

    # Cashier can record payments, cannot create tariffs or reverse payments
    assert client.get("/api/v1/payments/reconciliation", headers=cashier_headers).status_code == 200
    assert (
        client.post(
            "/api/v1/billing/tariffs",
            headers=cashier_headers,
            json={
                "code": "NO-ACCESS",
                "name": "Blocked",
                "connection_type": "residential",
                "fixed_monthly_charge": "10.00",
                "slabs": [{"tier_order": 1, "min_kwh": "0", "max_kwh": None, "rate_per_kwh": "0.10"}],
            },
        ).status_code
        == 403
    )

    # Field technician can list work orders & ingest telemetry, cannot generate bills
    assert client.get("/api/v1/field-ops/work-orders", headers=tech_headers).status_code == 200
    assert (
        client.post(
            "/api/v1/billing/generate-cycle",
            headers=tech_headers,
            json={"billing_period": "2026-12"},
        ).status_code
        == 403
    )

    # Billing officer cannot create users (admin-only)
    assert (
        client.post(
            "/api/v1/users",
            headers=billing_headers,
            json={
                "email": "x@veytrix.local",
                "full_name": "Test",
                "password": "Password123",
                "role": "cashier",
            },
        ).status_code
        == 403
    )

    # Customer self-service isolation: Elena Rostova (customer_id=2) can view her own account,
    # but CANNOT view customer #1 (Aarav Mehta) or admin customer list
    me = client.get("/api/v1/auth/me", headers=customer_headers).json()
    own_id = me["customer_id"]
    other_id = 1 if own_id != 1 else 2

    assert client.get(f"/api/v1/customers/{own_id}", headers=customer_headers).status_code == 200
    assert client.get(f"/api/v1/customers/{other_id}", headers=customer_headers).status_code == 403
    assert client.get("/api/v1/customers", headers=customer_headers).status_code == 403
    assert client.get("/api/v1/audit-logs", headers=customer_headers).status_code == 403
    assert client.get("/api/v1/dashboard/summary", headers=admin_headers).status_code == 200


def test_payment_idempotency_reversal_and_reconciliation(
    client: TestClient,
    cashier_headers: dict[str, str],
    billing_headers: dict[str, str],
    auditor_headers: dict[str, str],
) -> None:
    # Pick Elena Rostova (customer #2) who has a partially_paid latest bill
    acct = client.get("/api/v1/customers/2", headers=billing_headers).json()
    open_bill = next(b for b in acct["bills"] if Decimal(b["balance_due"]) > 0)
    due_before = Decimal(open_bill["balance_due"])

    idem_key = "idem-pay-elena-001"
    pay_payload = {
        "customer_id": 2,
        "bill_id": open_bill["id"],
        "amount": str(due_before),
        "payment_method": "online_upi",
        "reference_number": "UPI-774411",
    }

    r1 = client.post(
        "/api/v1/payments",
        headers={**cashier_headers, "Idempotency-Key": idem_key},
        json=pay_payload,
    )
    assert r1.status_code == 201
    p1 = r1.json()

    # Retrying with same Idempotency-Key and same body returns exact same payment, no double charge!
    r2 = client.post(
        "/api/v1/payments",
        headers={**cashier_headers, "Idempotency-Key": idem_key},
        json=pay_payload,
    )
    assert r2.status_code == 201
    assert r2.json()["id"] == p1["id"]
    assert r2.json()["receipt_number"] == p1["receipt_number"]

    # Reusing same Idempotency-Key with DIFFERENT amount fails with 409
    r_bad = client.post(
        "/api/v1/payments",
        headers={**cashier_headers, "Idempotency-Key": idem_key},
        json={**pay_payload, "amount": "10.00"},
    )
    assert r_bad.status_code == 409

    bill_paid = client.get(f"/api/v1/billing/bills/{open_bill['id']}", headers=billing_headers).json()
    assert bill_paid["status"] == "paid"
    assert Decimal(bill_paid["balance_due"]) == Decimal("0.00")

    # Cashier cannot reverse a payment (403); Billing officer reverses it cleanly
    assert (
        client.post(
            f"/api/v1/payments/{p1['id']}/reverse",
            headers=cashier_headers,
            json={"reason": "Bank bounce"},
        ).status_code
        == 403
    )

    rev = client.post(
        f"/api/v1/payments/{p1['id']}/reverse",
        headers=billing_headers,
        json={"reason": "ACH return NSF", "refund": False},
    )
    assert rev.status_code == 200
    assert rev.json()["status"] == "reversed"

    # Bill balance is restored after reversal!
    bill_restored = client.get(f"/api/v1/billing/bills/{open_bill['id']}", headers=billing_headers).json()
    assert Decimal(bill_restored["balance_due"]) == due_before
    assert bill_restored["status"] != "paid"

    # Reconciliation report & batch closing
    rec = client.get("/api/v1/payments/reconciliation", headers=auditor_headers).json()
    assert Decimal(rec["total_reversed"]) >= due_before

    batch_res = client.post(
        "/api/v1/payments/reconciliation/batches",
        headers=cashier_headers,
        json={
            "period_start": (date.today() - timedelta(days=30)).isoformat(),
            "period_end": date.today().isoformat(),
            "notes": "End of shift drawer close",
        },
    )
    assert batch_res.status_code == 201
    assert batch_res.json()["batch_code"].startswith("REC-")


def test_advanced_billing_tou_adjustments_estimated_and_versioning(
    client: TestClient, billing_headers: dict[str, str]
) -> None:
    # 1. Tariff versioning: create v2 of RES-STD
    tariffs = client.get("/api/v1/billing/tariffs", headers=billing_headers).json()
    res_std = next(t for t in tariffs if t["code"] == "RES-STD")
    v2_res = client.post(
        f"/api/v1/billing/tariffs/{res_std['id']}/new-version",
        headers=billing_headers,
        json={"fixed_monthly_charge": "14.50", "seasonal_multiplier": "1.100"},
    )
    assert v2_res.status_code == 201
    assert v2_res.json()["version"] == 2
    assert Decimal(v2_res.json()["fixed_monthly_charge"]) == Decimal("14.50")

    # 2. Bill adjustment (credit note)
    unpaid_bills = client.get("/api/v1/billing/bills?status=unpaid&page=1&page_size=1", headers=billing_headers).json()["items"]
    target = unpaid_bills[0]
    orig_total = Decimal(target["total_amount"])

    adj_res = client.post(
        f"/api/v1/billing/bills/{target['id']}/adjust",
        headers=billing_headers,
        json={
            "adjustment_type": "credit_note",
            "amount": "15.00",
            "reason": "Meter outage rebate credit",
        },
    )
    assert adj_res.status_code == 200
    assert Decimal(adj_res.json()["total_amount"]) < orig_total
    assert Decimal(adj_res.json()["adjustment_amount"]) == Decimal("-15.00")

    # 3. Estimated billing for disconnected-then-active or future month missing reading
    est_period = "2027-02"
    est_res = client.post(
        "/api/v1/billing/generate-estimated",
        headers=billing_headers,
        json={"billing_period": est_period, "connection_id": 1},
    )
    assert est_res.status_code == 201
    est_bills = est_res.json()
    assert len(est_bills) == 1
    assert est_bills[0]["is_estimated"] is True


def test_smart_meter_telemetry_ml_anomalies_and_field_ops(
    client: TestClient,
    admin_headers: dict[str, str],
    tech_headers: dict[str, str],
    customer_headers: dict[str, str],
) -> None:
    # 1. Single & batch telemetry ingestion + rollback validation
    meters = client.get("/api/v1/meters?status=active&page=1&page_size=50", headers=tech_headers).json()["items"]
    smart_meter = next(m for m in meters if m["meter_type"] == "smart_ami")
    base_reg = Decimal(smart_meter["last_reading_kwh"])
    ts1 = datetime.now(timezone.utc).replace(minute=0, second=0, microsecond=0) + timedelta(hours=2)

    bad_push = client.post(
        "/api/v1/smart-meters/ingest",
        headers=tech_headers,
        json={
            "meter_serial": smart_meter["meter_serial"],
            "recorded_at": ts1.isoformat(),
            "register_kwh": str(base_reg - Decimal("5.00")),
        },
    )
    assert bad_push.status_code == 422

    good_push = client.post(
        "/api/v1/smart-meters/ingest",
        headers=tech_headers,
        json={
            "meter_serial": smart_meter["meter_serial"],
            "recorded_at": ts1.isoformat(),
            "register_kwh": str(base_reg + Decimal("4.25")),
            "demand_kw": "5.20",
            "voltage_v": "231.40",
        },
    )
    assert good_push.status_code == 201
    assert Decimal(good_push.json()["interval_kwh"]) > Decimal("0")

    # 2. Consumption time series (hourly / daily / monthly)
    hourly = client.get(
        f"/api/v1/smart-meters/consumption-series?granularity=hourly&meter_id={smart_meter['id']}",
        headers=tech_headers,
    )
    assert hourly.status_code == 200
    assert len(hourly.json()) >= 10

    # 3. ML Anomaly detection scan & work order dispatch
    scan = client.post("/api/v1/anomalies/scan", headers=admin_headers)
    assert scan.status_code == 200
    alerts = client.get("/api/v1/anomalies", headers=admin_headers).json()
    assert len(alerts) >= 1

    # Dispatch field work order from first unlinked anomaly
    target_alert = next(a for a in alerts if a["linked_work_order_id"] is None)
    wo_res = client.post(
        f"/api/v1/anomalies/{target_alert['id']}/create-work-order",
        headers=admin_headers,
    )
    assert wo_res.status_code == 201
    wo = wo_res.json()
    assert wo["work_order_number"].startswith("WO-")

    # 4. Customer submits complaint via self-service portal, technician completes it with photo upload!
    me = client.get("/api/v1/auth/me", headers=customer_headers).json()
    cust_wo = client.post(
        "/api/v1/field-ops/work-orders",
        headers=customer_headers,
        json={
            "customer_id": me["customer_id"],
            "request_type": "general_complaint",
            "priority": "medium",
            "title": "Voltage fluctuation in evening",
            "description": "Lights dim slightly around 19:00 daily.",
        },
    )
    assert cust_wo.status_code == 201
    wo_id = cust_wo.json()["id"]

    tech_user = next(
        u
        for u in client.get("/api/v1/users?role=field_technician", headers=admin_headers).json()
    )
    assigned = client.patch(
        f"/api/v1/field-ops/work-orders/{wo_id}",
        headers=admin_headers,
        json={"assigned_technician_id": tech_user["id"], "status": "in_progress"},
    )
    assert assigned.status_code == 200
    assert assigned.json()["status"] == "in_progress"

    photo_res = client.post(
        f"/api/v1/field-ops/work-orders/{wo_id}/photos",
        headers=tech_headers,
        files={"file": ("meter_seal.png", b"\x89PNG\r\n\x1a\nfake-image", "image/png")},
    )
    assert photo_res.status_code == 200
    assert len(photo_res.json()["photo_urls"]) == 1

    completed = client.patch(
        f"/api/v1/field-ops/work-orders/{wo_id}",
        headers=tech_headers,
        json={
            "status": "completed",
            "inspection_notes": "Tightened neutral lug at junction box; voltage stable at 230.2V.",
        },
    )
    assert completed.status_code == 200
    assert completed.json()["status"] == "completed"


def test_async_billing_job_and_prometheus_metrics(
    client: TestClient, admin_headers: dict[str, str]
) -> None:
    period = date.today().strftime("%Y-%m")
    job_res = client.post(
        "/api/v1/jobs/billing-cycle",
        headers=admin_headers,
        json={"billing_period": period},
    )
    assert job_res.status_code == 202
    job = job_res.json()
    assert job["job_code"].startswith("JOB-")

    # TestClient executes BackgroundTasks before returning or immediately; verify job status
    status_res = client.get(f"/api/v1/jobs/{job['id']}", headers=admin_headers)
    assert status_res.status_code == 200
    finished = status_res.json()
    assert finished["status"] == "completed"
    assert finished["succeeded_items"] == 6

    metrics_res = client.get("/metrics")
    assert metrics_res.status_code == 200
    assert "veytrix_http_requests_total" in metrics_res.text
