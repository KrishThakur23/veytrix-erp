"""Bulk scale seeder to simulate up to 10,000+ households for benchmarking.

Usage:
    .venv/bin/python scripts/seed_scale.py --count 10000
"""

from __future__ import annotations

import argparse
import sys
import time
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy import select

from app.database import Base, SessionLocal, engine
from app.models import (
    ConnectionStatus,
    ConnectionType,
    Customer,
    CustomerStatus,
    ElectricityConnection,
    Meter,
    MeterReading,
    MeterStatus,
    MeterType,
    ReadingSource,
    TariffPlan,
)
from app.seed import seed_demo_data
from app.services.billing_engine import generate_billing_cycle
from app.services.codes import format_code, next_code_sequence


def seed_scale_households(count: int, generate_bills: bool = False) -> None:
    Base.metadata.create_all(bind=engine)
    db = SessionLocal()
    try:
        seed_demo_data(db)
        res_tariff = db.execute(
            select(TariffPlan)
            .where(TariffPlan.code == "RES-STD", TariffPlan.is_active.is_(True))
            .order_by(TariffPlan.version.desc())
            .limit(1)
        ).scalar_one()

        start_cust = next_code_sequence(db, Customer.customer_code, "CUST")
        start_conn = next_code_sequence(db, ElectricityConnection.account_number, "CONN")
        start_mtr = next_code_sequence(db, Meter.meter_serial, "MTR")

        now = datetime.now(timezone.utc)
        today = date.today()
        period = f"{today.year:04d}-{today.month:02d}"

        t0 = time.perf_counter()
        customers: list[Customer] = []
        for i in range(count):
            seq = start_cust + i
            customers.append(
                Customer(
                    customer_code=format_code("CUST", seq),
                    full_name=f"Household Resident {seq}",
                    email=f"household.{seq}@veytrix.local",
                    phone=f"+1-555-{100 + (seq % 899):03d}-{seq % 10000:04d}",
                    address=f"{100 + (seq % 900)} Grid Sector {(seq % 40) + 1} Ave",
                    city=["Northville", "Eastport", "Westgate", "Southside"][seq % 4],
                    postal_code=f"10{(seq % 5) + 1:02d}0",
                    account_status=CustomerStatus.active,
                    credit_balance=Decimal("0.00"),
                )
            )
        db.add_all(customers)
        db.flush()

        connections: list[ElectricityConnection] = []
        for i, cust in enumerate(customers):
            seq = start_conn + i
            connections.append(
                ElectricityConnection(
                    account_number=format_code("CONN", seq),
                    customer_id=cust.id,
                    tariff_plan_id=res_tariff.id,
                    connection_type=ConnectionType.residential,
                    service_address=f"{cust.address}, {cust.city}",
                    feeder_zone=f"District Substation {(seq % 20) + 1:02d}",
                    sanctioned_load_kw=Decimal("5.00"),
                    status=ConnectionStatus.active,
                    connected_at=now - timedelta(days=90),
                )
            )
        db.add_all(connections)
        db.flush()

        meters: list[Meter] = []
        for i, conn in enumerate(connections):
            seq = start_mtr + i
            init_val = Decimal(str(500 + (i % 4000)))
            delta = Decimal(str(120 + (i % 340)))
            meters.append(
                Meter(
                    meter_serial=format_code("MTR", seq),
                    connection_id=conn.id,
                    meter_type=MeterType.smart_ami if i % 2 == 0 else MeterType.single_phase,
                    manufacturer="Landis+Gyr",
                    model_number="E360",
                    multiplier=Decimal("1.00"),
                    initial_reading_kwh=init_val,
                    last_reading_kwh=init_val + delta,
                    status=MeterStatus.active,
                    installed_at=now - timedelta(days=90),
                )
            )
        db.add_all(meters)
        db.flush()

        readings: list[MeterReading] = []
        for i, mtr in enumerate(meters):
            delta = mtr.last_reading_kwh - mtr.initial_reading_kwh
            readings.append(
                MeterReading(
                    meter_id=mtr.id,
                    connection_id=mtr.connection_id,  # type: ignore[arg-type]
                    billing_period=period,
                    reading_date=today,
                    previous_reading_kwh=mtr.initial_reading_kwh,
                    current_reading_kwh=mtr.last_reading_kwh,
                    multiplier=Decimal("1.00"),
                    consumption_kwh=delta,
                    reading_source=ReadingSource.smart_ami,
                    recorded_by="Bulk AMI Import",
                    is_billed=False,
                )
            )
        db.add_all(readings)
        db.flush()

        billed_count = 0
        if generate_bills:
            bills, _, _ = generate_billing_cycle(db, period, issue_date=today)
            billed_count = len(bills)

        db.commit()
        elapsed = time.perf_counter() - t0
        print(
            f"Seeded {count} households (connections, meters, readings; billed={billed_count}) in {elapsed:.2f}s"
        )
    finally:
        db.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--count", type=int, default=10000)
    parser.add_argument("--generate-bills", action="store_true")
    args = parser.parse_args()
    seed_scale_households(args.count, generate_bills=args.generate_bills)
