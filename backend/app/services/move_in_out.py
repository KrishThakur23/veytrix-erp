"""IS-U style move-in and move-out.

Local model: an ``ElectricityConnection`` plays the role of premise + installation +
contract for one customer. A move-in therefore creates a new active connection (the new
contract) for the moving-in customer, installs a meter and records a zero-consumption
move-in reading as the baseline. A premise vacated by a move-out can be reused: pass its
connection as ``premise_connection_id`` and its address, zone, type, load, tariff and
(if still in stock) its meter are taken over.

A move-out records the final (move-out) reading, creates the final bill through the
regular billing engine when it can, otherwise marks the reading for final billing, and
closes the connection, returning its meter to stock.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time, timezone
from decimal import ROUND_HALF_UP, Decimal

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.models import (
    Bill,
    ConnectionEvent,
    ConnectionEventType,
    ConnectionStatus,
    ConnectionType,
    Customer,
    CustomerStatus,
    ElectricityConnection,
    Meter,
    MeterReading,
    MeterReadingPlausibility,
    MeterReadingReason,
    MeterStatus,
    MeterType,
    PlausibilityStatus,
    TariffPlan,
    User,
)
from app.services.audit import record_audit
from app.services.billing_engine import generate_bill_for_reading
from app.services.codes import generate_next_code
from app.services.meter_plausibility import evaluate_reading_plausibility

TWO_DP = Decimal("0.01")


def _q(value: Decimal | str | int | float) -> Decimal:
    return Decimal(str(value)).quantize(TWO_DP, rounding=ROUND_HALF_UP)


def _at_midnight(day: date) -> datetime:
    return datetime.combine(day, time.min, tzinfo=timezone.utc)


def _check_not_future(day: date, label: str) -> None:
    if day > date.today():
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=f"{label} cannot be in the future.",
        )


@dataclass
class NewMeterSpec:
    meter_type: MeterType
    manufacturer: str
    model_number: str
    multiplier: Decimal = Decimal("1.00")
    meter_serial: str | None = None


@dataclass
class MoveInResult:
    connection: ElectricityConnection
    meter: Meter
    reading: MeterReading


@dataclass
class MoveOutResult:
    connection: ElectricityConnection
    reading: MeterReading | None
    bill: Bill | None
    final_billing_status: str
    final_billing_note: str | None
    plausibility: MeterReadingPlausibility | None


def _pick_tariff(db: Session, connection_type: ConnectionType, tariff_plan_id: int | None) -> TariffPlan:
    if tariff_plan_id is not None:
        tariff = db.get(TariffPlan, tariff_plan_id)
        if not tariff or not tariff.is_active:
            raise HTTPException(status_code=404, detail="Active tariff plan not found.")
        if tariff.connection_type != connection_type:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail=f"Tariff {tariff.code} is for {tariff.connection_type.value} connections.",
            )
        return tariff
    tariff = db.execute(
        select(TariffPlan)
        .where(TariffPlan.connection_type == connection_type, TariffPlan.is_active.is_(True))
        .order_by(TariffPlan.is_default.desc(), TariffPlan.version.desc(), TariffPlan.id.asc())
        .limit(1)
    ).scalar_one_or_none()
    if not tariff:
        raise HTTPException(status_code=404, detail=f"No active tariff plan for {connection_type.value}.")
    return tariff


def _last_meter_of(db: Session, connection_id: int) -> Meter | None:
    meter_id = db.execute(
        select(MeterReading.meter_id)
        .where(MeterReading.connection_id == connection_id)
        .order_by(MeterReading.reading_date.desc(), MeterReading.id.desc())
        .limit(1)
    ).scalar_one_or_none()
    return db.get(Meter, meter_id) if meter_id else None


def perform_move_in(
    db: Session,
    *,
    actor: User,
    customer_id: int,
    move_in_date: date,
    initial_reading_kwh: Decimal,
    premise_connection_id: int | None = None,
    connection_type: ConnectionType | None = None,
    service_address: str | None = None,
    feeder_zone: str | None = None,
    sanctioned_load_kw: Decimal | None = None,
    tariff_plan_id: int | None = None,
    meter_id: int | None = None,
    new_meter: NewMeterSpec | None = None,
    notes: str | None = None,
) -> MoveInResult:
    """Create the new contract (connection), install the meter, record the move-in
    reading. The caller commits."""
    _check_not_future(move_in_date, "Move-in date")
    customer = db.get(Customer, customer_id)
    if not customer:
        raise HTTPException(status_code=404, detail="Customer not found.")
    if customer.account_status == CustomerStatus.closed:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Customer account is closed.")

    premise: ElectricityConnection | None = None
    if premise_connection_id is not None:
        premise = db.get(ElectricityConnection, premise_connection_id)
        if not premise:
            raise HTTPException(status_code=404, detail="Premise connection not found.")
        if premise.status != ConnectionStatus.closed:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=(
                    f"Premise {premise.account_number} is still {premise.status.value}; "
                    "perform the previous occupant's move-out first."
                ),
            )
        connection_type = connection_type or premise.connection_type
        service_address = service_address or premise.service_address
        feeder_zone = feeder_zone or premise.feeder_zone
        sanctioned_load_kw = sanctioned_load_kw or premise.sanctioned_load_kw
        if tariff_plan_id is None:
            old_tariff = db.get(TariffPlan, premise.tariff_plan_id)
            if old_tariff and old_tariff.is_active and old_tariff.connection_type == connection_type:
                tariff_plan_id = old_tariff.id
    if connection_type is None or not (service_address or "").strip() or not (feeder_zone or "").strip():
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Give premise_connection_id, or connection_type, service_address and feeder_zone.",
        )
    tariff = _pick_tariff(db, connection_type, tariff_plan_id)

    initial = _q(initial_reading_kwh)
    meter: Meter | None = None
    if meter_id is not None:
        meter = db.get(Meter, meter_id)
        if not meter:
            raise HTTPException(status_code=404, detail="Meter not found.")
    elif premise is not None and new_meter is None:
        candidate = _last_meter_of(db, premise.id)
        if candidate is not None and candidate.status == MeterStatus.in_stock:
            meter = candidate

    if meter is not None:
        if meter.status != MeterStatus.in_stock or meter.connection_id is not None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"Meter {meter.meter_serial} is {meter.status.value}; only in-stock meters can be installed.",
            )
        if initial < meter.last_reading_kwh:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail=(
                    f"Move-in reading ({initial} kWh) cannot be below meter {meter.meter_serial}'s "
                    f"last register ({meter.last_reading_kwh} kWh)."
                ),
            )
    elif new_meter is not None:
        serial = (
            new_meter.meter_serial.strip().upper()
            if new_meter.meter_serial and new_meter.meter_serial.strip()
            else generate_next_code(db, Meter.meter_serial, prefix="MTR", start=100001)
        )
        if db.execute(select(Meter.id).where(Meter.meter_serial == serial)).scalar_one_or_none() is not None:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=f"Meter serial {serial} already exists.")
        meter = Meter(
            meter_serial=serial,
            meter_type=new_meter.meter_type,
            manufacturer=new_meter.manufacturer.strip(),
            model_number=new_meter.model_number.strip(),
            multiplier=new_meter.multiplier,
            initial_reading_kwh=initial,
            last_reading_kwh=initial,
            status=MeterStatus.in_stock,
        )
        db.add(meter)
        db.flush()
    else:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Give meter_id (an in-stock meter) or new_meter details for the move-in.",
        )

    period = move_in_date.strftime("%Y-%m")
    now = datetime.now(timezone.utc)
    moved_in_at = _at_midnight(move_in_date)
    conn = ElectricityConnection(
        account_number=generate_next_code(db, ElectricityConnection.account_number, prefix="CONN"),
        customer_id=customer.id,
        tariff_plan_id=tariff.id,
        connection_type=connection_type,
        service_address=service_address.strip(),  # type: ignore[union-attr]
        feeder_zone=feeder_zone.strip(),  # type: ignore[union-attr]
        sanctioned_load_kw=sanctioned_load_kw or Decimal("5.00"),
        status=ConnectionStatus.active,
        connected_at=moved_in_at,
    )
    db.add(conn)
    db.flush()

    meter.connection_id = conn.id
    meter.status = MeterStatus.active
    meter.installed_at = moved_in_at
    meter.removed_at = None
    meter.last_reading_kwh = initial

    reason = "Move-in" + (f" at premise of {premise.account_number}" if premise else "")
    db.add_all(
        [
            ConnectionEvent(
                connection_id=conn.id,
                event_type=ConnectionEventType.created,
                new_status=ConnectionStatus.active.value,
                reason=reason,
                notes=notes,
                actor_email=actor.email,
                occurred_at=now,
            ),
            ConnectionEvent(
                connection_id=conn.id,
                event_type=ConnectionEventType.meter_assigned,
                new_status=meter.meter_serial,
                reason=f"Move-in meter installation, reading {initial} kWh",
                actor_email=actor.email,
                occurred_at=now,
            ),
        ]
    )
    reading = MeterReading(
        meter_id=meter.id,
        connection_id=conn.id,
        billing_period=period,
        reading_date=move_in_date,
        previous_reading_kwh=initial,
        current_reading_kwh=initial,
        multiplier=meter.multiplier,
        consumption_kwh=Decimal("0.00"),
        reading_reason=MeterReadingReason.move_in,
        recorded_by=actor.full_name,
        notes="Move-in reading (billing baseline)",
        # Zero-consumption baseline: nothing to bill.
        is_billed=True,
    )
    db.add(reading)
    db.flush()

    record_audit(
        db,
        actor=actor,
        action="connection.move_in",
        entity_type="connection",
        entity_id=conn.id,
        entity_ref=conn.account_number,
        customer_id=customer.id,
        summary=f"Move-in of {customer.customer_code} at {conn.service_address} ({conn.account_number})",
        after_state={
            "account_number": conn.account_number,
            "move_in_date": move_in_date,
            "meter_serial": meter.meter_serial,
            "initial_reading_kwh": initial,
            "tariff": tariff.code,
            "premise_connection_id": premise.id if premise else None,
        },
    )
    return MoveInResult(connection=conn, meter=meter, reading=reading)


def perform_move_out(
    db: Session,
    *,
    actor: User,
    connection_id: int,
    move_out_date: date,
    final_reading_kwh: Decimal | None,
    reason: str | None = None,
    generate_final_bill: bool = True,
) -> MoveOutResult:
    """Record the final reading, bill it (or mark it for final billing) and close the
    connection. The caller commits."""
    _check_not_future(move_out_date, "Move-out date")
    conn = db.get(ElectricityConnection, connection_id)
    if not conn:
        raise HTTPException(status_code=404, detail="Electricity connection not found.")
    if conn.status == ConnectionStatus.closed:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Connection is already closed.")

    meter = db.execute(
        select(Meter).where(Meter.connection_id == conn.id, Meter.status == MeterStatus.active)
    ).scalar_one_or_none()
    now = datetime.now(timezone.utc)
    reading: MeterReading | None = None
    bill: Bill | None = None
    check: MeterReadingPlausibility | None = None
    final_status = "no_meter"
    final_note: str | None = None

    if meter is not None:
        if final_reading_kwh is None:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail=f"final_reading_kwh is required (active meter {meter.meter_serial}).",
            )
        final = _q(final_reading_kwh)
        if final < meter.last_reading_kwh:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail=f"Final reading ({final} kWh) cannot be below the last register ({meter.last_reading_kwh} kWh).",
            )
        last_date = db.execute(
            select(MeterReading.reading_date)
            .where(MeterReading.meter_id == meter.id)
            .order_by(MeterReading.reading_date.desc())
            .limit(1)
        ).scalar_one_or_none()
        if last_date is not None and move_out_date < last_date:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail=f"Move-out date is before the last reading on this meter ({last_date}).",
            )
        period = move_out_date.strftime("%Y-%m")
        previous = _q(meter.last_reading_kwh)
        reading = MeterReading(
            meter_id=meter.id,
            connection_id=conn.id,
            billing_period=period,
            reading_date=move_out_date,
            previous_reading_kwh=previous,
            current_reading_kwh=final,
            multiplier=meter.multiplier,
            consumption_kwh=_q((final - previous) * meter.multiplier),
            reading_reason=MeterReadingReason.move_out,
            recorded_by=actor.full_name,
            notes="Move-out final reading",
            is_billed=False,
        )
        meter.last_reading_kwh = final
        db.add(reading)
        db.flush()
        check = evaluate_reading_plausibility(db, reading)

        if not generate_final_bill:
            final_status = "pending_final_billing"
            final_note = "Final billing requested later."
        elif check is not None and check.status == PlausibilityStatus.implausible:
            final_status = "pending_final_billing"
            final_note = "Held: final reading is implausible; resolve it, then bill the reading."
        else:
            try:
                bill = generate_bill_for_reading(
                    db,
                    reading,
                    due_days=get_settings().default_bill_due_days,
                    notes=f"Final bill (move-out {move_out_date.isoformat()})",
                    actor=actor,
                )
                final_status = "billed"
            except HTTPException as exc:
                # e.g. this period was already billed for the connection.
                final_status = "pending_final_billing"
                final_note = str(exc.detail)
        if final_status == "pending_final_billing":
            reading.notes = f"Move-out final reading - marked for final billing. {final_note or ''}".strip()[:255]

        meter.status = MeterStatus.in_stock
        meter.connection_id = None
        meter.removed_at = _at_midnight(move_out_date)

    prev_status = conn.status.value
    conn.status = ConnectionStatus.closed
    close_reason = (reason or "").strip() or "Customer move-out"
    db.add(
        ConnectionEvent(
            connection_id=conn.id,
            event_type=ConnectionEventType.closed,
            previous_status=prev_status,
            new_status=ConnectionStatus.closed.value,
            reason=f"Move-out on {move_out_date.isoformat()}: {close_reason}"[:255],
            notes=final_note,
            actor_email=actor.email,
            occurred_at=_at_midnight(move_out_date) if move_out_date < now.date() else now,
        )
    )
    record_audit(
        db,
        actor=actor,
        action="connection.move_out",
        entity_type="connection",
        entity_id=conn.id,
        entity_ref=conn.account_number,
        customer_id=conn.customer_id,
        summary=f"Move-out from {conn.account_number} on {move_out_date.isoformat()} ({final_status})",
        before_state={"status": prev_status},
        after_state={
            "status": ConnectionStatus.closed.value,
            "final_reading_kwh": reading.current_reading_kwh if reading else None,
            "final_invoice": bill.invoice_number if bill else None,
            "final_billing_status": final_status,
        },
    )
    db.flush()
    return MoveOutResult(
        connection=conn,
        reading=reading,
        bill=bill,
        final_billing_status=final_status,
        final_billing_note=final_note,
        plausibility=check,
    )
