from __future__ import annotations

from datetime import date
from decimal import Decimal

from fastapi.testclient import TestClient


def test_seed_and_dashboard_summary(client: TestClient, admin_headers: dict[str, str]) -> None:
    res = client.get("/api/v1/dashboard/summary", headers=admin_headers)
    assert res.status_code == 200
    data = res.json()
    assert data["total_customers"] == 20
    assert data["total_connections"] == 20
    assert data["active_connections"] == 19
    assert data["disconnected_connections"] == 1
    assert data["unbilled_readings_count"] == 6
    assert data["open_anomaly_alerts"] >= 1
    assert data["pending_work_orders"] >= 2
    assert len(data["feeder_zones"]) >= 5
    assert len(data["by_connection_type"]) == 3


def test_full_erp_end_to_end_lifecycle(client: TestClient, admin_headers: dict[str, str]) -> None:
    cust_res = client.post(
        "/api/v1/customers",
        headers=admin_headers,
        json={
            "full_name": "Jordan Mercer",
            "email": "Jordan.Mercer@Example.com",
            "phone": "+1-555-900-1234",
            "national_id": "NID-99001",
            "address": "742 Evergreen Terrace",
            "city": "Northville",
            "postal_code": "10101",
        },
    )
    assert cust_res.status_code == 201
    customer = cust_res.json()
    assert customer["customer_code"].startswith("CUST-")
    assert customer["email"] == "jordan.mercer@example.com"

    dup_res = client.post(
        "/api/v1/customers",
        headers=admin_headers,
        json={
            "full_name": "Duplicate User",
            "email": "jordan.mercer@example.com",
            "phone": "+1-555-900-9999",
            "address": "1 Main St",
            "city": "Northville",
            "postal_code": "10101",
        },
    )
    assert dup_res.status_code == 409

    conn_res = client.post(
        "/api/v1/connections",
        headers=admin_headers,
        json={
            "customer_id": customer["id"],
            "connection_type": "residential",
            "service_address": "742 Evergreen Terrace, Northville",
            "feeder_zone": "North Substation - Feeder 02",
            "sanctioned_load_kw": "5.00",
        },
    )
    assert conn_res.status_code == 201
    connection = conn_res.json()
    assert connection["account_number"].startswith("CONN-")
    assert connection["tariff_code"] == "RES-STD"
    assert connection["status"] == "active"

    disc_res = client.post(
        f"/api/v1/connections/{connection['id']}/disconnect",
        headers=admin_headers,
        json={"reason": "Panel upgrade request"},
    )
    assert disc_res.status_code == 200
    assert disc_res.json()["status"] == "disconnected"

    reconn_res = client.post(
        f"/api/v1/connections/{connection['id']}/reconnect",
        headers=admin_headers,
        json={"reason": "Inspection passed", "apply_reconnection_fee": True},
    )
    assert reconn_res.status_code == 200
    reconn_data = reconn_res.json()
    assert reconn_data["status"] == "active"
    assert Decimal(reconn_data["pending_reconnection_fee"]) == Decimal("35.00")
    assert len(reconn_data["events"]) == 3

    meter_res = client.post(
        "/api/v1/meters",
        headers=admin_headers,
        json={
            "connection_id": connection["id"],
            "meter_type": "smart_ami",
            "manufacturer": "Landis+Gyr",
            "model_number": "E360",
            "multiplier": "1.00",
            "initial_reading_kwh": "1000.00",
        },
    )
    assert meter_res.status_code == 201
    meter = meter_res.json()
    assert meter["meter_serial"].startswith("MTR-")
    assert meter["status"] == "active"

    bad_read = client.post(
        "/api/v1/meters/readings",
        headers=admin_headers,
        json={
            "meter_id": meter["id"],
            "billing_period": "2026-12",
            "reading_date": "2026-12-10",
            "current_reading_kwh": "950.00",
        },
    )
    assert bad_read.status_code == 422

    read_res = client.post(
        "/api/v1/meters/readings",
        headers=admin_headers,
        json={
            "meter_id": meter["id"],
            "billing_period": "2026-12",
            "reading_date": "2026-12-10",
            "current_reading_kwh": "1350.00",
            "reading_source": "smart_ami",
        },
    )
    assert read_res.status_code == 201
    reading = read_res.json()
    assert Decimal(reading["consumption_kwh"]) == Decimal("350.00")

    bill_res = client.post(
        "/api/v1/billing/generate",
        headers=admin_headers,
        json={"meter_reading_id": reading["id"], "issue_date": "2026-12-10", "due_days": 15},
    )
    assert bill_res.status_code == 201
    bill = bill_res.json()
    assert bill["invoice_number"].startswith("INV-202612-")
    assert Decimal(bill["energy_charge"]) == Decimal("60.50")
    assert Decimal(bill["fixed_charge"]) == Decimal("12.00")
    assert Decimal(bill["fuel_adjustment_charge"]) == Decimal("5.25")
    assert Decimal(bill["additional_charges"]) == Decimal("35.00")
    assert Decimal(bill["subtotal"]) == Decimal("112.75")
    assert Decimal(bill["tax_amount"]) == Decimal("9.02")
    assert Decimal(bill["total_amount"]) == Decimal("121.77")
    assert Decimal(bill["balance_due"]) == Decimal("121.77")
    assert bill["status"] == "unpaid"

    inv_res = client.get(f"/api/v1/billing/bills/{bill['id']}/invoice", headers=admin_headers)
    assert inv_res.status_code == 200
    assert inv_res.json()["bill"]["invoice_number"] == bill["invoice_number"]
    assert len(inv_res.json()["bill"]["line_items"]) == 7

    p1_res = client.post(
        "/api/v1/payments",
        headers=admin_headers,
        json={
            "customer_id": customer["id"],
            "amount": "50.00",
            "payment_method": "card",
            "bill_id": bill["id"],
            "reference_number": "CARD-4401",
        },
    )
    assert p1_res.status_code == 201
    p1 = p1_res.json()
    assert p1["receipt_number"].startswith("RCP-")
    assert Decimal(p1["allocated_amount"]) == Decimal("50.00")

    b_after_p1 = client.get(f"/api/v1/billing/bills/{bill['id']}", headers=admin_headers).json()
    assert b_after_p1["status"] == "partially_paid"
    assert Decimal(b_after_p1["balance_due"]) == Decimal("71.77")

    p2_res = client.post(
        "/api/v1/payments",
        headers=admin_headers,
        json={
            "customer_id": customer["id"],
            "amount": "100.00",
            "payment_method": "bank_transfer",
            "reference_number": "ACH-9902",
        },
    )
    assert p2_res.status_code == 201
    p2 = p2_res.json()
    assert Decimal(p2["allocated_amount"]) == Decimal("71.77")
    assert Decimal(p2["unapplied_credit"]) == Decimal("28.23")

    receipt_res = client.get(f"/api/v1/payments/{p2['id']}/receipt", headers=admin_headers)
    assert receipt_res.status_code == 200
    assert Decimal(receipt_res.json()["remaining_outstanding_balance"]) == Decimal("0.00")
    assert Decimal(receipt_res.json()["customer"]["credit_balance"]) == Decimal("28.23")

    r2_res = client.post(
        "/api/v1/meters/readings",
        headers=admin_headers,
        json={
            "meter_id": meter["id"],
            "billing_period": "2027-01",
            "reading_date": "2027-01-10",
            "current_reading_kwh": "1450.00",
        },
    )
    assert r2_res.status_code == 201
    b2_res = client.post(
        "/api/v1/billing/generate",
        headers=admin_headers,
        json={"meter_reading_id": r2_res.json()["id"], "issue_date": "2027-01-10"},
    )
    assert b2_res.status_code == 201
    b2 = b2_res.json()
    assert Decimal(b2["total_amount"]) == Decimal("27.54")
    assert Decimal(b2["credit_applied"]) == Decimal("27.54")
    assert Decimal(b2["balance_due"]) == Decimal("0.00")
    assert b2["status"] == "paid"

    cust_acct = client.get(f"/api/v1/customers/{customer['id']}", headers=admin_headers).json()
    assert Decimal(cust_acct["customer"]["credit_balance"]) == Decimal("0.69")
    assert len(cust_acct["audit_logs"]) >= 6


def test_industrial_multiplier_meter_replacement_and_batch_cycle(
    client: TestClient, admin_headers: dict[str, str]
) -> None:
    cust = client.post(
        "/api/v1/customers",
        headers=admin_headers,
        json={
            "full_name": "Titan Steelworks",
            "email": "ap@titansteel.example.com",
            "phone": "+1-555-800-4400",
            "address": "900 Forge Way",
            "city": "Port Industrial",
            "postal_code": "10509",
        },
    ).json()

    conn = client.post(
        "/api/v1/connections",
        headers=admin_headers,
        json={
            "customer_id": cust["id"],
            "connection_type": "industrial",
            "service_address": "900 Forge Way, Port Industrial",
            "feeder_zone": "Industrial HV - Feeder 03",
            "sanctioned_load_kw": "350.00",
        },
    ).json()
    assert conn["tariff_code"] == "IND-HV"

    m1 = client.post(
        "/api/v1/meters",
        headers=admin_headers,
        json={
            "connection_id": conn["id"],
            "meter_type": "three_phase",
            "multiplier": "10.00",
            "initial_reading_kwh": "5000.00",
        },
    ).json()

    m2 = client.post(
        "/api/v1/meters",
        headers=admin_headers,
        json={
            "meter_type": "smart_ami",
            "multiplier": "10.00",
            "initial_reading_kwh": "0.00",
        },
    ).json()
    conflict_assign = client.post(
        f"/api/v1/meters/{m2['id']}/assign",
        headers=admin_headers,
        json={"connection_id": conn["id"], "replace_existing": False},
    )
    assert conflict_assign.status_code == 409

    swap_assign = client.post(
        f"/api/v1/meters/{m2['id']}/assign",
        headers=admin_headers,
        json={"connection_id": conn["id"], "replace_existing": True, "reason": "Smart AMI upgrade"},
    )
    assert swap_assign.status_code == 200
    assert swap_assign.json()["status"] == "active"

    old_meters = client.get(f"/api/v1/meters?q={m1['meter_serial']}", headers=admin_headers).json()["items"]
    assert old_meters[0]["status"] == "retired"

    today_period = date.today().strftime("%Y-%m")
    reading = client.post(
        "/api/v1/meters/readings",
        headers=admin_headers,
        json={
            "meter_id": m2["id"],
            "billing_period": today_period,
            "reading_date": date.today().isoformat(),
            "current_reading_kwh": "600.00",
        },
    ).json()
    assert Decimal(reading["consumption_kwh"]) == Decimal("6000.00")

    cycle_res = client.post(
        "/api/v1/billing/generate-cycle",
        headers=admin_headers,
        json={"billing_period": today_period},
    )
    assert cycle_res.status_code == 200
    cycle = cycle_res.json()
    assert cycle["generated_count"] == 7

    bills = client.get(
        f"/api/v1/billing/bills?connection_id={conn['id']}", headers=admin_headers
    ).json()["items"]
    assert len(bills) == 1
    assert Decimal(bills[0]["demand_charge"]) > Decimal("0.00")
    void_res = client.post(f"/api/v1/billing/bills/{bills[0]['id']}/void", headers=admin_headers)
    assert void_res.status_code == 200
    assert void_res.json()["status"] == "void"

    refreshed_reading = client.get(
        f"/api/v1/meters/readings?meter_id={m2['id']}", headers=admin_headers
    ).json()["items"][0]
    assert refreshed_reading["is_billed"] is False


def test_tariff_validation_and_creation(client: TestClient, billing_headers: dict[str, str]) -> None:
    bad_tariff = client.post(
        "/api/v1/billing/tariffs",
        headers=billing_headers,
        json={
            "code": "BAD-SLAB",
            "name": "Invalid Gap Slab",
            "connection_type": "residential",
            "fixed_monthly_charge": "10.00",
            "slabs": [
                {"tier_order": 1, "min_kwh": "0", "max_kwh": "100", "rate_per_kwh": "0.10"},
                {"tier_order": 2, "min_kwh": "105", "max_kwh": None, "rate_per_kwh": "0.20"},
            ],
        },
    )
    assert bad_tariff.status_code == 422

    good_tariff = client.post(
        "/api/v1/billing/tariffs",
        headers=billing_headers,
        json={
            "code": "COM-GREEN",
            "name": "Commercial Green Power",
            "connection_type": "commercial",
            "fixed_monthly_charge": "50.00",
            "fuel_adjustment_per_kwh": "0.0100",
            "tax_rate_percent": "10.00",
            "slabs": [
                {"tier_order": 1, "min_kwh": "0", "max_kwh": "1000", "rate_per_kwh": "0.2200"},
                {"tier_order": 2, "min_kwh": "1000", "max_kwh": None, "rate_per_kwh": "0.2700"},
            ],
        },
    )
    assert good_tariff.status_code == 201
    assert len(good_tariff.json()["slabs"]) == 2


def test_connection_close_void_guard_and_pagination(
    client: TestClient, admin_headers: dict[str, str]
) -> None:
    page1 = client.get("/api/v1/customers?page=1&page_size=5", headers=admin_headers).json()
    assert len(page1["items"]) == 5
    assert page1["total"] == 20
    assert page1["total_pages"] == 4

    search_res = client.get("/api/v1/customers?q=Sunrise", headers=admin_headers).json()
    assert search_res["total"] == 1
    assert "Sunrise Artisan Bakery" in search_res["items"][0]["full_name"]

    paid_bills = client.get(
        "/api/v1/billing/bills?status=paid&page=1&page_size=1", headers=admin_headers
    ).json()["items"]
    assert len(paid_bills) == 1
    void_paid = client.post(f"/api/v1/billing/bills/{paid_bills[0]['id']}/void", headers=admin_headers)
    assert void_paid.status_code == 409

    conns = client.get("/api/v1/connections?status=active&page=1&page_size=1", headers=admin_headers).json()["items"]
    conn = conns[0]
    meter_serial = conn["active_meter_serial"]
    assert meter_serial is not None

    close_res = client.post(
        f"/api/v1/connections/{conn['id']}/close",
        headers=admin_headers,
        json={"reason": "Premises demolished"},
    )
    assert close_res.status_code == 200
    assert close_res.json()["status"] == "closed"

    meter_after = client.get(f"/api/v1/meters?q={meter_serial}", headers=admin_headers).json()["items"][0]
    assert meter_after["status"] == "in_stock"
    assert meter_after["connection_id"] is None
