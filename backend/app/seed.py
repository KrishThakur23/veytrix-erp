from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import (
    ConnectionEvent,
    ConnectionEventType,
    ConnectionStatus,
    ConnectionType,
    Customer,
    CustomerStatus,
    ElectricityConnection,
    FieldWorkOrder,
    Meter,
    MeterReading,
    MeterStatus,
    MeterType,
    PaymentMethod,
    ReadingSource,
    TariffBillingModel,
    TariffPlan,
    TariffSlab,
    User,
    UserRole,
    WorkOrderPriority,
    WorkOrderStatus,
    WorkOrderType,
)
from app.services.anomaly_detector import run_anomaly_detection_scan
from app.services.audit import record_audit
from app.services.auth import hash_password
from app.services.billing_engine import (
    generate_bill_for_reading,
    mark_overdue_bills,
    record_customer_payment,
)
from app.services.codes import format_code
from app.services.smart_meter_service import simulate_smart_meter_readings


def _month_str(year: int, month: int) -> str:
    while month <= 0:
        month += 12
        year -= 1
    return f"{year:04d}-{month:02d}"


def seed_demo_data(db: Session) -> bool:
    """Populate initial Veytrix ERP 2.0 users, tariffs, customers, telemetry, anomalies, and work orders."""
    existing_tariff = db.execute(select(TariffPlan.id).limit(1)).scalar_one_or_none()
    if existing_tariff is not None:
        return False

    today = date.today()
    curr_period = _month_str(today.year, today.month)
    prev1_period = _month_str(today.year, today.month - 1)
    prev2_period = _month_str(today.year, today.month - 2)
    now = datetime.now(timezone.utc)

    demo_pw_hash = hash_password("Veytrix2026!")

    # 1. Seed Employee RBAC Users
    admin_user = User(
        email="admin@veytrix.local",
        full_name="Morgan Reyes (System Admin)",
        password_hash=demo_pw_hash,
        role=UserRole.admin,
    )
    billing_user = User(
        email="billing@veytrix.local",
        full_name="Clara Chen (Billing Officer)",
        password_hash=demo_pw_hash,
        role=UserRole.billing_officer,
    )
    tech_user = User(
        email="tech@veytrix.local",
        full_name="Samir Patel (Field Technician)",
        password_hash=demo_pw_hash,
        role=UserRole.field_technician,
    )
    cashier_user = User(
        email="cashier@veytrix.local",
        full_name="Alicia Gomez (Cashier)",
        password_hash=demo_pw_hash,
        role=UserRole.cashier,
    )
    auditor_user = User(
        email="auditor@veytrix.local",
        full_name="Victor Vance (Internal Auditor)",
        password_hash=demo_pw_hash,
        role=UserRole.auditor,
    )
    db.add_all([admin_user, billing_user, tech_user, cashier_user, auditor_user])
    db.flush()

    # 2. Seed Tariff Plans (Tiered, Subsidized Lifeline, Time-of-Use, Demand-Based Industrial)
    tariffs_spec = [
        {
            "code": "RES-STD",
            "name": "Residential Standard Tiered",
            "connection_type": ConnectionType.residential,
            "billing_model": TariffBillingModel.tiered,
            "fixed_monthly_charge": Decimal("12.00"),
            "fuel_adjustment_per_kwh": Decimal("0.0150"),
            "peak_rate_per_kwh": None,
            "off_peak_rate_per_kwh": None,
            "demand_charge_per_kw": Decimal("0.00"),
            "seasonal_multiplier": Decimal("1.000"),
            "subsidy_percent": Decimal("0.00"),
            "subsidy_max_kwh": None,
            "tax_rate_percent": Decimal("8.00"),
            "late_fee_percent": Decimal("2.00"),
            "reconnection_fee": Decimal("35.00"),
            "is_default": True,
            "description": "Standard progressive slab tariff for household residential supply.",
            "slabs": [
                (1, Decimal("0"), Decimal("100"), Decimal("0.1200")),
                (2, Decimal("100"), Decimal("300"), Decimal("0.1800")),
                (3, Decimal("300"), None, Decimal("0.2500")),
            ],
        },
        {
            "code": "RES-LIFE",
            "name": "Residential Lifeline Subsidized",
            "connection_type": ConnectionType.residential,
            "billing_model": TariffBillingModel.tiered,
            "fixed_monthly_charge": Decimal("6.00"),
            "fuel_adjustment_per_kwh": Decimal("0.0100"),
            "peak_rate_per_kwh": None,
            "off_peak_rate_per_kwh": None,
            "demand_charge_per_kw": Decimal("0.00"),
            "seasonal_multiplier": Decimal("1.000"),
            "subsidy_percent": Decimal("20.00"),
            "subsidy_max_kwh": Decimal("150.00"),
            "tax_rate_percent": Decimal("5.00"),
            "late_fee_percent": Decimal("1.50"),
            "reconnection_fee": Decimal("15.00"),
            "is_default": False,
            "description": "Government-subsidized lifeline tariff (20% energy discount up to 150 kWh).",
            "slabs": [
                (1, Decimal("0"), Decimal("150"), Decimal("0.0800")),
                (2, Decimal("150"), None, Decimal("0.1600")),
            ],
        },
        {
            "code": "RES-TOU",
            "name": "Residential Smart Time-of-Use",
            "connection_type": ConnectionType.residential,
            "billing_model": TariffBillingModel.time_of_use,
            "fixed_monthly_charge": Decimal("14.00"),
            "fuel_adjustment_per_kwh": Decimal("0.0150"),
            "peak_rate_per_kwh": Decimal("0.2800"),
            "off_peak_rate_per_kwh": Decimal("0.1100"),
            "demand_charge_per_kw": Decimal("0.00"),
            "seasonal_multiplier": Decimal("1.000"),
            "subsidy_percent": Decimal("0.00"),
            "subsidy_max_kwh": None,
            "tax_rate_percent": Decimal("8.00"),
            "late_fee_percent": Decimal("2.00"),
            "reconnection_fee": Decimal("35.00"),
            "is_default": False,
            "description": "Peak (17:00–21:00) and off-peak pricing for Smart AMI households.",
            "slabs": [
                (1, Decimal("0"), None, Decimal("0.1600")),
            ],
        },
        {
            "code": "COM-STD",
            "name": "Commercial Business Tiered",
            "connection_type": ConnectionType.commercial,
            "billing_model": TariffBillingModel.tiered,
            "fixed_monthly_charge": Decimal("45.00"),
            "fuel_adjustment_per_kwh": Decimal("0.0200"),
            "peak_rate_per_kwh": None,
            "off_peak_rate_per_kwh": None,
            "demand_charge_per_kw": Decimal("4.50"),
            "seasonal_multiplier": Decimal("1.000"),
            "subsidy_percent": Decimal("0.00"),
            "subsidy_max_kwh": None,
            "tax_rate_percent": Decimal("12.00"),
            "late_fee_percent": Decimal("3.00"),
            "reconnection_fee": Decimal("75.00"),
            "is_default": True,
            "description": "Commercial retail, clinic, and hospitality supply tariff with light demand charge.",
            "slabs": [
                (1, Decimal("0"), Decimal("500"), Decimal("0.2100")),
                (2, Decimal("500"), Decimal("2000"), Decimal("0.2600")),
                (3, Decimal("2000"), None, Decimal("0.3100")),
            ],
        },
        {
            "code": "IND-HV",
            "name": "Industrial High-Voltage Demand",
            "connection_type": ConnectionType.industrial,
            "billing_model": TariffBillingModel.demand_tiered,
            "fixed_monthly_charge": Decimal("180.00"),
            "fuel_adjustment_per_kwh": Decimal("0.0250"),
            "peak_rate_per_kwh": None,
            "off_peak_rate_per_kwh": None,
            "demand_charge_per_kw": Decimal("12.50"),
            "seasonal_multiplier": Decimal("1.000"),
            "subsidy_percent": Decimal("0.00"),
            "subsidy_max_kwh": None,
            "tax_rate_percent": Decimal("15.00"),
            "late_fee_percent": Decimal("3.50"),
            "reconnection_fee": Decimal("250.00"),
            "is_default": True,
            "description": "Three-phase industrial tariff with $12.50/kW peak demand charge.",
            "slabs": [
                (1, Decimal("0"), Decimal("5000"), Decimal("0.1700")),
                (2, Decimal("5000"), Decimal("20000"), Decimal("0.1950")),
                (3, Decimal("20000"), None, Decimal("0.2200")),
            ],
        },
    ]

    tariff_by_code: dict[str, TariffPlan] = {}
    for spec in tariffs_spec:
        plan = TariffPlan(
            code=spec["code"],
            version=1,
            name=spec["name"],
            connection_type=spec["connection_type"],
            billing_model=spec["billing_model"],
            fixed_monthly_charge=spec["fixed_monthly_charge"],
            fuel_adjustment_per_kwh=spec["fuel_adjustment_per_kwh"],
            peak_rate_per_kwh=spec["peak_rate_per_kwh"],
            off_peak_rate_per_kwh=spec["off_peak_rate_per_kwh"],
            demand_charge_per_kw=spec["demand_charge_per_kw"],
            seasonal_multiplier=spec["seasonal_multiplier"],
            subsidy_percent=spec["subsidy_percent"],
            subsidy_max_kwh=spec["subsidy_max_kwh"],
            tax_rate_percent=spec["tax_rate_percent"],
            late_fee_percent=spec["late_fee_percent"],
            reconnection_fee=spec["reconnection_fee"],
            effective_from=today - timedelta(days=180),
            is_active=True,
            is_default=spec["is_default"],
            description=spec["description"],
        )
        for order, min_k, max_k, rate in spec["slabs"]:
            plan.slabs.append(
                TariffSlab(tier_order=order, min_kwh=min_k, max_kwh=max_k, rate_per_kwh=rate)
            )
        db.add(plan)
        tariff_by_code[spec["code"]] = plan

    db.flush()

    # 3. Customers + Connections + Meters + Readings
    # Note: index 8 (Devon Brooks) & index 5 (Sofia Alvarez) include realistic consumption anomalies!
    sample_accounts = [
        ("Aarav Mehta", "aarav.mehta@example.com", "+1-555-201-0101", "NID-88101", "14 Oakridge Ave", "Northville", "10101", ConnectionType.residential, "RES-STD", "North Substation - Feeder 02", Decimal("5.00"), MeterType.smart_ami, Decimal("1.00"), Decimal("1200.00"), [240, 265, 290], "paid_all"),
        ("Elena Rostova", "elena.rostova@example.com", "+1-555-201-0102", "NID-88102", "88 Maple St, Apt 4B", "Northville", "10102", ConnectionType.residential, "RES-TOU", "North Substation - Feeder 02", Decimal("5.00"), MeterType.smart_ami, Decimal("1.00"), Decimal("3400.00"), [310, 355, 380], "partial_latest"),
        ("Marcus Vance", "marcus.vance@example.com", "+1-555-201-0103", "NID-88103", "212 Cedar Ln", "Eastport", "10204", ConnectionType.residential, "RES-LIFE", "East Grid - Feeder 05", Decimal("3.00"), MeterType.single_phase, Decimal("1.00"), Decimal("850.00"), [115, 130, 142], "paid_all"),
        ("Priya Nair", "priya.nair@example.com", "+1-555-201-0104", "NID-88104", "77 Harbor Blvd", "Eastport", "10201", ConnectionType.residential, "RES-STD", "East Grid - Feeder 05", Decimal("7.00"), MeterType.smart_ami, Decimal("1.00"), Decimal("4100.00"), [420, 460, 410], "unbilled_current"),
        ("Liam O'Connor", "liam.oconnor@example.com", "+1-555-201-0105", "NID-88105", "509 Birchwood Ct", "Westgate", "10310", ConnectionType.residential, "RES-STD", "West Substation - Feeder 01", Decimal("5.00"), MeterType.single_phase, Decimal("1.00"), Decimal("2190.00"), [195, 210, 225], "overdue_prev"),
        ("Sofia Alvarez", "sofia.alvarez@example.com", "+1-555-201-0106", "NID-88106", "31 Pinecrest Dr", "Westgate", "10312", ConnectionType.residential, "RES-STD", "West Substation - Feeder 01", Decimal("5.00"), MeterType.smart_ami, Decimal("1.00"), Decimal("980.00"), [325, 335, 78], "unbilled_current"),
        ("Noah Takahashi", "noah.takahashi@example.com", "+1-555-201-0107", "NID-88107", "195 Elm Grove", "Central District", "10004", ConnectionType.residential, "RES-STD", "Central Substation - Feeder 01", Decimal("5.00"), MeterType.single_phase, Decimal("1.00"), Decimal("1650.00"), [170, 185, 205], "paid_all"),
        ("Hannah Lindqvist", "hannah.lindqvist@example.com", "+1-555-201-0108", "NID-88108", "402 Summit Terrace", "Northville", "10108", ConnectionType.residential, "RES-STD", "North Substation - Feeder 04", Decimal("8.00"), MeterType.smart_ami, Decimal("1.00"), Decimal("5200.00"), [390, 425, 445], "unpaid_current"),
        ("Devon Brooks", "devon.brooks@example.com", "+1-555-201-0109", "NID-88109", "18 Willow Way", "Southside", "10402", ConnectionType.residential, "RES-LIFE", "South Grid - Feeder 03", Decimal("3.00"), MeterType.single_phase, Decimal("1.00"), Decimal("610.00"), [315, 330, 82], "paid_all"),
        ("Chloe Moreau", "chloe.moreau@example.com", "+1-555-201-0110", "NID-88110", "630 Riverside Pkwy", "Southside", "10409", ConnectionType.residential, "RES-STD", "South Grid - Feeder 03", Decimal("6.00"), MeterType.smart_ami, Decimal("1.00"), Decimal("2740.00"), [260, 285, 305], "unbilled_current"),
        ("Sunrise Artisan Bakery LLC", "accounts@sunrisebakery.example.com", "+1-555-302-0201", "TAX-44021", "105 Market Square", "Central District", "10001", ConnectionType.commercial, "COM-STD", "Central Substation - Feeder 02", Decimal("35.00"), MeterType.three_phase, Decimal("1.00"), Decimal("18400.00"), [1450, 1520, 1610], "paid_all"),
        ("MetroHealth Urgent Clinic", "billing@metrohealth.example.com", "+1-555-302-0202", "TAX-44022", "820 Civic Center Rd", "Central District", "10002", ConnectionType.commercial, "COM-STD", "Central Substation - Feeder 02", Decimal("60.00"), MeterType.smart_ami, Decimal("2.00"), Decimal("24100.00"), [1220, 1290, 1340], "unpaid_current"),
        ("Harborview Boutique Hotel", "finance@harborview.example.com", "+1-555-302-0203", "TAX-44023", "12 Pier Front Ave", "Eastport", "10201", ConnectionType.commercial, "COM-STD", "East Grid - Feeder 01", Decimal("90.00"), MeterType.three_phase, Decimal("2.00"), Decimal("41000.00"), [1850, 1940, 2080], "partial_latest"),
        ("GreenLeaf Fresh Market", "ops@greenleafmart.example.com", "+1-555-302-0204", "TAX-44024", "445 Commerce Blvd", "Westgate", "10305", ConnectionType.commercial, "COM-STD", "West Substation - Feeder 03", Decimal("50.00"), MeterType.three_phase, Decimal("1.00"), Decimal("29500.00"), [2150, 2240, 2310], "unbilled_current"),
        ("Apex Cold Storage Co.", "ap@apexcold.example.com", "+1-555-409-0301", "IND-99011", "1900 Industrial Park Rd", "Port Industrial", "10501", ConnectionType.industrial, "IND-HV", "Industrial HV - Feeder 01", Decimal("250.00"), MeterType.three_phase, Decimal("10.00"), Decimal("52000.00"), [1820, 1910, 1995], "paid_all"),
        ("Vanguard Precision Metals", "finance@vanguardmetals.example.com", "+1-555-409-0302", "IND-99012", "2240 Foundry Row", "Port Industrial", "10502", ConnectionType.industrial, "IND-HV", "Industrial HV - Feeder 02", Decimal("400.00"), MeterType.three_phase, Decimal("10.00"), Decimal("81500.00"), [2450, 2600, 2720], "unbilled_current"),
        ("Kiran Verma", "kiran.verma@example.com", "+1-555-201-0117", "NID-88117", "92 Station Rd", "Southside", "10411", ConnectionType.residential, "RES-STD", "South Grid - Feeder 01", Decimal("5.00"), MeterType.single_phase, Decimal("1.00"), Decimal("3100.00"), [210, 190, 0], "disconnected_overdue"),
        ("Nadia Petrova", "nadia.petrova@example.com", "+1-555-201-0118", "NID-88118", "345 Laurel Ave", "Northville", "10105", ConnectionType.residential, "RES-STD", "North Substation - Feeder 03", Decimal("5.00"), MeterType.smart_ami, Decimal("1.00"), Decimal("1920.00"), [180, 120, 215], "reconnected"),
        ("Pacific Logistics Hub", "accounts@pacificlogistics.example.com", "+1-555-409-0303", "IND-99013", "3100 Freight Terminal Way", "Port Industrial", "10504", ConnectionType.industrial, "IND-HV", "Industrial HV - Feeder 01", Decimal("180.00"), MeterType.three_phase, Decimal("5.00"), Decimal("33200.00"), [1640, 1710, 1780], "paid_all"),
        ("Zara Al-Mansoor", "zara.almansoor@example.com", "+1-555-201-0120", "NID-88120", "158 Magnolia St", "Central District", "10008", ConnectionType.residential, "RES-STD", "Central Substation - Feeder 04", Decimal("5.00"), MeterType.smart_ami, Decimal("1.00"), Decimal("4300.00"), [340, 360, 375], "unbilled_current"),
    ]

    seeded_customers: list[Customer] = []
    seeded_conns: list[ElectricityConnection] = []
    seeded_meters: list[Meter] = []

    for idx, row in enumerate(sample_accounts, start=1):
        (
            full_name,
            email,
            phone,
            national_id,
            address,
            city,
            postal_code,
            conn_type,
            tariff_code,
            feeder_zone,
            load_kw,
            meter_type,
            multiplier,
            init_reading,
            deltas,
            scenario,
        ) = row

        customer = Customer(
            customer_code=format_code("CUST", idx),
            full_name=full_name,
            email=email,
            phone=phone,
            national_id=national_id,
            address=address,
            city=city,
            postal_code=postal_code,
            account_status=CustomerStatus.active,
            credit_balance=Decimal("0.00"),
        )
        db.add(customer)
        db.flush()
        seeded_customers.append(customer)

        tariff = tariff_by_code[tariff_code]
        conn_status = (
            ConnectionStatus.disconnected
            if scenario == "disconnected_overdue"
            else ConnectionStatus.active
        )
        conn = ElectricityConnection(
            account_number=format_code("CONN", idx),
            customer_id=customer.id,
            tariff_plan_id=tariff.id,
            connection_type=conn_type,
            service_address=f"{address}, {city}",
            feeder_zone=feeder_zone,
            sanctioned_load_kw=load_kw,
            status=conn_status,
            pending_reconnection_fee=Decimal("35.00") if scenario == "reconnected" else Decimal("0.00"),
            connected_at=now - timedelta(days=120),
            disconnected_at=(now - timedelta(days=18))
            if scenario in ("disconnected_overdue", "reconnected")
            else None,
            reconnected_at=(now - timedelta(days=5)) if scenario == "reconnected" else None,
            disconnection_reason="Non-payment past 30 days" if scenario == "disconnected_overdue" else None,
        )
        db.add(conn)
        db.flush()
        seeded_conns.append(conn)

        db.add(
            ConnectionEvent(
                connection_id=conn.id,
                event_type=ConnectionEventType.created,
                previous_status=None,
                new_status=ConnectionStatus.active.value,
                reason="Initial service provisioning",
                actor_email=admin_user.email,
                occurred_at=now - timedelta(days=120),
            )
        )
        if scenario == "disconnected_overdue":
            db.add(
                ConnectionEvent(
                    connection_id=conn.id,
                    event_type=ConnectionEventType.disconnected,
                    previous_status=ConnectionStatus.active.value,
                    new_status=ConnectionStatus.disconnected.value,
                    reason="Overdue invoice non-payment",
                    actor_email=tech_user.email,
                    occurred_at=now - timedelta(days=18),
                )
            )
        elif scenario == "reconnected":
            db.add(
                ConnectionEvent(
                    connection_id=conn.id,
                    event_type=ConnectionEventType.disconnected,
                    previous_status=ConnectionStatus.active.value,
                    new_status=ConnectionStatus.disconnected.value,
                    reason="Temporary safety & arrears hold",
                    actor_email=tech_user.email,
                    occurred_at=now - timedelta(days=18),
                )
            )
            db.add(
                ConnectionEvent(
                    connection_id=conn.id,
                    event_type=ConnectionEventType.reconnected,
                    previous_status=ConnectionStatus.disconnected.value,
                    new_status=ConnectionStatus.active.value,
                    reason="Arrears cleared and supply restored",
                    actor_email=tech_user.email,
                    occurred_at=now - timedelta(days=5),
                )
            )

        meter = Meter(
            meter_serial=format_code("MTR", 100000 + idx),
            connection_id=conn.id,
            meter_type=meter_type,
            manufacturer="Schneider Electric" if conn_type != ConnectionType.industrial else "ABB GridTech",
            model_number="iEM3155" if meter_type != MeterType.smart_ami else "Landis+Gyr E360",
            multiplier=multiplier,
            initial_reading_kwh=init_reading,
            last_reading_kwh=init_reading,
            status=MeterStatus.active,
            installed_at=now - timedelta(days=120),
        )
        db.add(meter)
        db.flush()
        seeded_meters.append(meter)

        periods = [
            (prev2_period, today - timedelta(days=65), deltas[0]),
            (prev1_period, today - timedelta(days=34), deltas[1]),
            (curr_period, today - timedelta(days=2), deltas[2]),
        ]

        running_reg = init_reading
        for p_idx, (period, r_date, delta_reg) in enumerate(periods):
            if scenario == "disconnected_overdue" and p_idx == 2:
                continue
            prev_reg = running_reg
            curr_reg = prev_reg + Decimal(str(delta_reg))
            consumption = (curr_reg - prev_reg) * multiplier

            reading = MeterReading(
                meter_id=meter.id,
                connection_id=conn.id,
                billing_period=period,
                reading_date=r_date,
                previous_reading_kwh=prev_reg,
                current_reading_kwh=curr_reg,
                multiplier=multiplier,
                consumption_kwh=consumption,
                peak_kwh=(consumption * Decimal("0.42")).quantize(Decimal("0.01"))
                if tariff.billing_model == TariffBillingModel.time_of_use
                else None,
                off_peak_kwh=(consumption * Decimal("0.58")).quantize(Decimal("0.01"))
                if tariff.billing_model == TariffBillingModel.time_of_use
                else None,
                peak_demand_kw=(load_kw * Decimal("0.78")).quantize(Decimal("0.01"))
                if conn_type != ConnectionType.residential
                else None,
                reading_source=ReadingSource.smart_ami
                if meter_type == MeterType.smart_ami
                else ReadingSource.manual,
                recorded_by="AMI Telemetry" if meter_type == MeterType.smart_ami else "Field Operator",
                is_billed=False,
            )
            db.add(reading)
            db.flush()
            running_reg = curr_reg
            meter.last_reading_kwh = running_reg

            should_bill = p_idx < 2 or scenario != "unbilled_current"
            if should_bill:
                bill = generate_bill_for_reading(
                    db,
                    reading,
                    issue_date=r_date + timedelta(days=1),
                    due_days=15,
                    actor=billing_user,
                )
                if p_idx == 0 and scenario != "disconnected_overdue":
                    record_customer_payment(
                        db,
                        customer_id=customer.id,
                        amount=bill.total_amount,
                        payment_method=PaymentMethod.bank_transfer
                        if idx % 2 == 0
                        else PaymentMethod.online_upi,
                        bill_id=bill.id,
                        reference_number=f"TXN-{10000 + idx * 10 + p_idx}",
                        paid_at=now - timedelta(days=52),
                        actor=cashier_user,
                    )
                elif p_idx == 1 and scenario not in ("overdue_prev", "disconnected_overdue"):
                    record_customer_payment(
                        db,
                        customer_id=customer.id,
                        amount=bill.total_amount,
                        payment_method=PaymentMethod.card
                        if idx % 3 == 0
                        else PaymentMethod.bank_transfer,
                        bill_id=bill.id,
                        reference_number=f"TXN-{10000 + idx * 10 + p_idx}",
                        paid_at=now - timedelta(days=20),
                        actor=cashier_user,
                    )
                elif p_idx == 2:
                    if scenario == "paid_all":
                        record_customer_payment(
                            db,
                            customer_id=customer.id,
                            amount=bill.total_amount,
                            payment_method=PaymentMethod.online_upi,
                            bill_id=bill.id,
                            reference_number=f"TXN-{10000 + idx * 10 + p_idx}",
                            paid_at=now - timedelta(days=1),
                            actor=cashier_user,
                        )
                    elif scenario == "partial_latest":
                        part = (bill.total_amount * Decimal("0.50")).quantize(Decimal("0.01"))
                        record_customer_payment(
                            db,
                            customer_id=customer.id,
                            amount=part,
                            payment_method=PaymentMethod.cash,
                            bill_id=bill.id,
                            reference_number=f"CSH-{10000 + idx}",
                            paid_at=now - timedelta(days=1),
                            actor=cashier_user,
                        )

    # 4. Customer Self-Service Portal User Accounts
    db.add_all(
        [
            User(
                email=seeded_customers[1].email,
                full_name=seeded_customers[1].full_name,
                password_hash=demo_pw_hash,
                role=UserRole.customer,
                customer_id=seeded_customers[1].id,
            ),
            User(
                email=seeded_customers[0].email,
                full_name=seeded_customers[0].full_name,
                password_hash=demo_pw_hash,
                role=UserRole.customer,
                customer_id=seeded_customers[0].id,
            ),
        ]
    )

    # 5. Spare Warehouse & Faulty Meters
    db.add_all(
        [
            Meter(
                meter_serial=format_code("MTR", 100091),
                connection_id=None,
                meter_type=MeterType.smart_ami,
                manufacturer="Landis+Gyr",
                model_number="E360 LTE",
                multiplier=Decimal("1.00"),
                initial_reading_kwh=Decimal("0.00"),
                last_reading_kwh=Decimal("0.00"),
                status=MeterStatus.in_stock,
            ),
            Meter(
                meter_serial=format_code("MTR", 100092),
                connection_id=None,
                meter_type=MeterType.three_phase,
                manufacturer="Schneider Electric",
                model_number="PM5350",
                multiplier=Decimal("5.00"),
                initial_reading_kwh=Decimal("0.00"),
                last_reading_kwh=Decimal("0.00"),
                status=MeterStatus.in_stock,
            ),
            Meter(
                meter_serial=format_code("MTR", 100093),
                connection_id=None,
                meter_type=MeterType.single_phase,
                manufacturer="Itron",
                model_number="ACE2000",
                multiplier=Decimal("1.00"),
                initial_reading_kwh=Decimal("1400.00"),
                last_reading_kwh=Decimal("4890.00"),
                status=MeterStatus.faulty,
                removed_at=now - timedelta(days=45),
            ),
        ]
    )

    mark_overdue_bills(db, as_of_date=today)

    # 6. Simulate 24 hours of Smart Meter Telemetry across smart meters
    simulate_smart_meter_readings(db, hours=24)

    # 7. Run ML Isolation Forest + Statistical Anomaly Scan
    run_anomaly_detection_scan(db)

    # 8. Seed Realistic Field Work Orders
    wo_prefix = f"WO-{today.strftime('%Y%m')}"
    db.add_all(
        [
            FieldWorkOrder(
                work_order_number=format_code(wo_prefix, 1),
                customer_id=seeded_customers[1].id,
                connection_id=seeded_conns[1].id,
                meter_id=seeded_meters[1].id,
                assigned_technician_id=tech_user.id,
                request_type=WorkOrderType.faulty_meter,
                priority=WorkOrderPriority.high,
                status=WorkOrderStatus.assigned,
                title="Verify Smart Meter Display Flicker",
                description="Customer reported intermittent LCD readout flicker via self-service portal.",
                source="customer_portal",
                scheduled_for=now + timedelta(days=1),
                created_by_user_id=admin_user.id,
            ),
            FieldWorkOrder(
                work_order_number=format_code(wo_prefix, 2),
                customer_id=seeded_customers[16].id,
                connection_id=seeded_conns[16].id,
                meter_id=seeded_meters[16].id,
                assigned_technician_id=tech_user.id,
                request_type=WorkOrderType.disconnection,
                priority=WorkOrderPriority.medium,
                status=WorkOrderStatus.completed,
                title="Execute Delinquent Supply Disconnection",
                description="Disconnected feeder tap following 30-day overdue notice.",
                source="billing_system",
                inspection_notes="Seal #SL-40921 applied cleanly at pole box.",
                started_at=now - timedelta(days=18),
                completed_at=now - timedelta(days=18),
                created_by_user_id=billing_user.id,
            ),
            FieldWorkOrder(
                work_order_number=format_code(wo_prefix, 3),
                customer_id=seeded_customers[11].id,
                connection_id=seeded_conns[11].id,
                meter_id=seeded_meters[11].id,
                assigned_technician_id=None,
                request_type=WorkOrderType.meter_replace,
                priority=WorkOrderPriority.medium,
                status=WorkOrderStatus.open,
                title="CT Ratio Calibration & Seal Audit",
                description="Scheduled commercial periodic calibration check for clinic supply.",
                source="admin",
                created_by_user_id=admin_user.id,
            ),
        ]
    )

    record_audit(
        db,
        actor=admin_user,
        action="system.seeded",
        entity_type="system",
        summary="Initialized Veytrix ERP 2.0 demo dataset (users, tariffs, customers, telemetry, ML anomalies, work orders)",
    )
    db.commit()
    return True
