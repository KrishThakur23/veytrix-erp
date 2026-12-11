from __future__ import annotations

import logging
import math
from datetime import datetime, timezone
from decimal import Decimal, ROUND_HALF_UP

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, joinedload

from app.database import get_db
from app.models import (
    ConnectionEvent,
    ConnectionEventType,
    ConnectionStatus,
    Customer,
    ElectricityConnection,
    Meter,
    MeterReading,
    MeterReadingReason,
    MeterStatus,
    MeterType,
    User,
    UserRole,
)
from app.schemas import (
    MeterAssignRequest,
    MeterCreate,
    MeterOut,
    MeterReadingCreate,
    MeterReadingOut,
    PaginatedResponse,
)
from app.services.audit import record_audit
from app.services.meter_plausibility import evaluate_reading_plausibility
from app.services.sap_isu.hooks import notify_entity_changed
from app.services.auth import EMPLOYEE_READ_ROLES, ensure_customer_access, require_roles
from app.services.codes import generate_next_code
from app.services.queries import serialize_meter, serialize_reading

router = APIRouter(prefix="/api/v1/meters", tags=["Meters & Readings"])
logger = logging.getLogger(__name__)


def _load_meter(db: Session, meter_id: int) -> Meter:
    meter = db.execute(
        select(Meter)
        .options(joinedload(Meter.connection).joinedload(ElectricityConnection.customer))
        .where(Meter.id == meter_id)
    ).scalar_one_or_none()
    if not meter:
        raise HTTPException(status_code=404, detail="Meter not found.")
    return meter


@router.get("", response_model=PaginatedResponse[MeterOut])
def list_meters(
    q: str | None = Query(default=None),
    meter_status: MeterStatus | None = Query(default=None, alias="status"),
    meter_type: MeterType | None = Query(default=None),
    connection_id: int | None = Query(default=None),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=200),
    db: Session = Depends(get_db),
    actor: User = Depends(require_roles(*EMPLOYEE_READ_ROLES, UserRole.customer)),
) -> PaginatedResponse[MeterOut]:
    filters = []
    if meter_status is not None:
        filters.append(Meter.status == meter_status)
    if meter_type is not None:
        filters.append(Meter.meter_type == meter_type)
    if connection_id is not None:
        filters.append(Meter.connection_id == connection_id)
    if actor.role == UserRole.customer:
        filters.append(ElectricityConnection.customer_id == actor.customer_id)

    stmt = (
        select(Meter)
        .outerjoin(ElectricityConnection, Meter.connection_id == ElectricityConnection.id)
        .outerjoin(Customer, ElectricityConnection.customer_id == Customer.id)
    )
    count_stmt = (
        select(func.count(Meter.id))
        .outerjoin(ElectricityConnection, Meter.connection_id == ElectricityConnection.id)
        .outerjoin(Customer, ElectricityConnection.customer_id == Customer.id)
    )

    if q and q.strip():
        pattern = f"%{q.strip()}%"
        filters.append(
            or_(
                Meter.meter_serial.ilike(pattern),
                Meter.manufacturer.ilike(pattern),
                Meter.model_number.ilike(pattern),
                ElectricityConnection.account_number.ilike(pattern),
                Customer.full_name.ilike(pattern),
            )
        )

    total = int(db.execute(count_stmt.where(*filters)).scalar_one())
    total_pages = max(1, math.ceil(total / page_size))

    rows = list(
        db.execute(
            stmt.options(joinedload(Meter.connection).joinedload(ElectricityConnection.customer))
            .where(*filters)
            .order_by(Meter.id.desc())
            .offset((page - 1) * page_size)
            .limit(page_size)
        ).scalars()
    )

    return PaginatedResponse(
        items=[serialize_meter(m) for m in rows],
        total=total,
        page=page,
        page_size=page_size,
        total_pages=total_pages,
    )


@router.post("", response_model=MeterOut, status_code=status.HTTP_201_CREATED)
def create_meter(
    payload: MeterCreate,
    db: Session = Depends(get_db),
    actor: User = Depends(require_roles(UserRole.admin, UserRole.field_technician, UserRole.billing_officer)),
) -> MeterOut:
    serial = (
        payload.meter_serial.strip().upper()
        if payload.meter_serial and payload.meter_serial.strip()
        else generate_next_code(db, Meter.meter_serial, prefix="MTR", start=100001)
    )

    existing_serial = db.execute(
        select(Meter.id).where(Meter.meter_serial == serial)
    ).scalar_one_or_none()
    if existing_serial is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Meter serial {serial} already exists.",
        )

    now = datetime.now(timezone.utc)
    meter_status = MeterStatus.in_stock
    installed_at = None
    customer_id = None

    if payload.connection_id is not None:
        conn = db.get(ElectricityConnection, payload.connection_id)
        if not conn:
            raise HTTPException(status_code=404, detail="Target connection not found.")
        if conn.status == ConnectionStatus.closed:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Cannot install a meter on a closed connection.",
            )
        existing_active = db.execute(
            select(Meter).where(
                Meter.connection_id == conn.id, Meter.status == MeterStatus.active
            )
        ).scalar_one_or_none()
        if existing_active is not None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=(
                    f"Connection {conn.account_number} already has active meter "
                    f"{existing_active.meter_serial}. Use assign with replace_existing=true."
                ),
            )
        meter_status = MeterStatus.active
        installed_at = now
        customer_id = conn.customer_id

    meter = Meter(
        meter_serial=serial,
        connection_id=payload.connection_id,
        meter_type=payload.meter_type,
        manufacturer=payload.manufacturer.strip(),
        model_number=payload.model_number.strip(),
        multiplier=payload.multiplier,
        initial_reading_kwh=payload.initial_reading_kwh,
        last_reading_kwh=payload.initial_reading_kwh,
        status=meter_status,
        installed_at=installed_at,
    )
    db.add(meter)
    db.flush()

    if payload.connection_id is not None:
        db.add(
            ConnectionEvent(
                connection_id=payload.connection_id,
                event_type=ConnectionEventType.meter_assigned,
                previous_status=None,
                new_status=serial,
                reason="Initial meter installation",
                actor_email=actor.email,
                occurred_at=now,
            )
        )

    record_audit(
        db,
        actor=actor,
        action="meter.created",
        entity_type="meter",
        entity_id=meter.id,
        entity_ref=meter.meter_serial,
        customer_id=customer_id,
        summary=f"Registered meter {meter.meter_serial} ({meter.status.value})",
        after_state={"meter_serial": meter.meter_serial, "connection_id": meter.connection_id},
    )

    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Meter assignment conflicts with an existing meter.",
        ) from exc

    notify_entity_changed(db, "meter", meter.id, actor_email=actor.email)
    return serialize_meter(_load_meter(db, meter.id))


@router.post("/{meter_id}/assign", response_model=MeterOut)
def assign_meter(
    meter_id: int,
    payload: MeterAssignRequest,
    db: Session = Depends(get_db),
    actor: User = Depends(require_roles(UserRole.admin, UserRole.field_technician, UserRole.billing_officer)),
) -> MeterOut:
    meter = _load_meter(db, meter_id)
    if meter.status == MeterStatus.active and meter.connection_id == payload.connection_id:
        return serialize_meter(meter)
    if meter.status in (MeterStatus.faulty, MeterStatus.retired):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Meter {meter.meter_serial} is {meter.status.value} and cannot be assigned.",
        )
    if meter.connection_id is not None and meter.status == MeterStatus.active:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Meter {meter.meter_serial} is already active on another connection.",
        )

    conn = db.get(ElectricityConnection, payload.connection_id)
    if not conn:
        raise HTTPException(status_code=404, detail="Target connection not found.")
    if conn.status == ConnectionStatus.closed:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Cannot assign a meter to a closed connection.",
        )

    now = datetime.now(timezone.utc)
    existing_active = db.execute(
        select(Meter).where(
            Meter.connection_id == conn.id, Meter.status == MeterStatus.active
        )
    ).scalar_one_or_none()

    event_type = ConnectionEventType.meter_assigned
    prev_serial = None
    if existing_active is not None:
        if not payload.replace_existing:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=(
                    f"Connection {conn.account_number} already has active meter "
                    f"{existing_active.meter_serial}. Set replace_existing=true to swap."
                ),
            )
        prev_serial = existing_active.meter_serial
        existing_active.status = MeterStatus.retired
        existing_active.removed_at = now
        event_type = ConnectionEventType.meter_replaced

    meter.connection_id = conn.id
    meter.status = MeterStatus.active
    meter.installed_at = now
    meter.removed_at = None

    db.add(
        ConnectionEvent(
            connection_id=conn.id,
            event_type=event_type,
            previous_status=prev_serial,
            new_status=meter.meter_serial,
            reason=payload.reason or ("Meter replacement" if prev_serial else "Meter assigned"),
            actor_email=actor.email,
            occurred_at=now,
        )
    )
    record_audit(
        db,
        actor=actor,
        action="meter.replaced" if prev_serial else "meter.assigned",
        entity_type="meter",
        entity_id=meter.id,
        entity_ref=meter.meter_serial,
        customer_id=conn.customer_id,
        summary=f"Assigned meter {meter.meter_serial} to {conn.account_number}"
        + (f" (replacing {prev_serial})" if prev_serial else ""),
        before_state={"previous_meter": prev_serial},
        after_state={"meter_serial": meter.meter_serial, "connection": conn.account_number},
    )
    db.commit()
    return serialize_meter(_load_meter(db, meter.id))


@router.post("/{meter_id}/unassign", response_model=MeterOut)
def unassign_meter(
    meter_id: int,
    mark_faulty: bool = Query(default=False),
    db: Session = Depends(get_db),
    actor: User = Depends(require_roles(UserRole.admin, UserRole.field_technician)),
) -> MeterOut:
    meter = _load_meter(db, meter_id)
    if meter.connection_id is None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail="Meter is not assigned to any connection."
        )
    prev_conn_id = meter.connection_id
    cust_id = meter.connection.customer_id if meter.connection else None
    meter.connection_id = None
    meter.status = MeterStatus.faulty if mark_faulty else MeterStatus.in_stock
    meter.removed_at = datetime.now(timezone.utc)
    record_audit(
        db,
        actor=actor,
        action="meter.unassigned",
        entity_type="meter",
        entity_id=meter.id,
        entity_ref=meter.meter_serial,
        customer_id=cust_id,
        summary=f"Unassigned meter {meter.meter_serial} -> {meter.status.value}",
        before_state={"connection_id": prev_conn_id, "status": "active"},
        after_state={"connection_id": None, "status": meter.status.value},
    )
    db.commit()
    return serialize_meter(_load_meter(db, meter.id))


@router.get("/readings", response_model=PaginatedResponse[MeterReadingOut])
def list_meter_readings(
    q: str | None = Query(default=None),
    billing_period: str | None = Query(default=None),
    is_billed: bool | None = Query(default=None),
    connection_id: int | None = Query(default=None),
    meter_id: int | None = Query(default=None),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=200),
    db: Session = Depends(get_db),
    actor: User = Depends(require_roles(*EMPLOYEE_READ_ROLES, UserRole.customer)),
) -> PaginatedResponse[MeterReadingOut]:
    filters = []
    if billing_period:
        filters.append(MeterReading.billing_period == billing_period)
    if is_billed is not None:
        filters.append(MeterReading.is_billed == is_billed)
    if connection_id is not None:
        filters.append(MeterReading.connection_id == connection_id)
    if meter_id is not None:
        filters.append(MeterReading.meter_id == meter_id)
    if actor.role == UserRole.customer:
        filters.append(ElectricityConnection.customer_id == actor.customer_id)

    stmt = (
        select(MeterReading)
        .join(Meter, MeterReading.meter_id == Meter.id)
        .join(ElectricityConnection, MeterReading.connection_id == ElectricityConnection.id)
        .join(Customer, ElectricityConnection.customer_id == Customer.id)
    )
    count_stmt = (
        select(func.count(MeterReading.id))
        .join(Meter, MeterReading.meter_id == Meter.id)
        .join(ElectricityConnection, MeterReading.connection_id == ElectricityConnection.id)
        .join(Customer, ElectricityConnection.customer_id == Customer.id)
    )

    if q and q.strip():
        pattern = f"%{q.strip()}%"
        filters.append(
            or_(
                Meter.meter_serial.ilike(pattern),
                ElectricityConnection.account_number.ilike(pattern),
                Customer.full_name.ilike(pattern),
                MeterReading.billing_period.ilike(pattern),
            )
        )

    total = int(db.execute(count_stmt.where(*filters)).scalar_one())
    total_pages = max(1, math.ceil(total / page_size))

    rows = list(
        db.execute(
            stmt.options(
                joinedload(MeterReading.meter),
                joinedload(MeterReading.connection).joinedload(ElectricityConnection.customer),
            )
            .where(*filters)
            .order_by(MeterReading.reading_date.desc(), MeterReading.id.desc())
            .offset((page - 1) * page_size)
            .limit(page_size)
        ).scalars()
    )

    return PaginatedResponse(
        items=[serialize_reading(r) for r in rows],
        total=total,
        page=page,
        page_size=page_size,
        total_pages=total_pages,
    )


@router.post("/readings", response_model=MeterReadingOut, status_code=status.HTTP_201_CREATED)
def record_meter_reading(
    payload: MeterReadingCreate,
    db: Session = Depends(get_db),
    actor: User = Depends(require_roles(UserRole.admin, UserRole.field_technician, UserRole.billing_officer)),
) -> MeterReadingOut:
    meter = db.execute(
        select(Meter)
        .options(joinedload(Meter.connection).joinedload(ElectricityConnection.customer))
        .where(Meter.id == payload.meter_id)
    ).scalar_one_or_none()
    if not meter:
        raise HTTPException(status_code=404, detail="Meter not found.")
    if meter.connection_id is None or meter.connection is None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Meter {meter.meter_serial} is not assigned to any connection.",
        )
    if meter.status != MeterStatus.active:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Meter {meter.meter_serial} has status {meter.status.value} and cannot accept readings.",
        )
    if meter.connection.status == ConnectionStatus.closed:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Cannot record meter readings on a closed connection.",
        )

    existing_period = db.execute(
        select(MeterReading.id).where(
            MeterReading.meter_id == meter.id,
            MeterReading.billing_period == payload.billing_period,
            MeterReading.reading_reason == MeterReadingReason.periodic,
        )
    ).scalar_one_or_none()
    if existing_period is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(
                f"A reading for meter {meter.meter_serial} in billing period "
                f"{payload.billing_period} already exists."
            ),
        )

    previous_kwh = Decimal(str(meter.last_reading_kwh)).quantize(Decimal("0.01"))
    current_kwh = Decimal(str(payload.current_reading_kwh)).quantize(Decimal("0.01"))
    if current_kwh < previous_kwh:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=(
                f"Current reading ({current_kwh} kWh) cannot be less than previous "
                f"meter register ({previous_kwh} kWh)."
            ),
        )

    consumption_kwh = ((current_kwh - previous_kwh) * meter.multiplier).quantize(
        Decimal("0.01"), rounding=ROUND_HALF_UP
    )

    reading = MeterReading(
        meter_id=meter.id,
        connection_id=meter.connection.id,
        billing_period=payload.billing_period,
        reading_date=payload.reading_date,
        previous_reading_kwh=previous_kwh,
        current_reading_kwh=current_kwh,
        multiplier=meter.multiplier,
        consumption_kwh=consumption_kwh,
        peak_kwh=payload.peak_kwh,
        off_peak_kwh=payload.off_peak_kwh,
        peak_demand_kw=payload.peak_demand_kw,
        reading_source=payload.reading_source,
        recorded_by=payload.recorded_by.strip() or actor.full_name,
        notes=payload.notes,
        is_billed=False,
    )
    meter.last_reading_kwh = current_kwh
    db.add(reading)
    db.flush()

    record_audit(
        db,
        actor=actor,
        action="meter_reading.created",
        entity_type="meter_reading",
        entity_id=reading.id,
        entity_ref=f"{meter.meter_serial}:{reading.billing_period}",
        customer_id=meter.connection.customer_id,
        summary=(
            f"Recorded reading on {meter.meter_serial} ({reading.billing_period}): "
            f"{previous_kwh} -> {current_kwh} = {consumption_kwh} kWh"
        ),
        before_state={"last_reading_kwh": previous_kwh},
        after_state={"current_reading_kwh": current_kwh, "consumption_kwh": consumption_kwh},
    )
    # IS-U style plausibility check: flags (never blocks) unusual consumption.
    check = None
    try:
        check = evaluate_reading_plausibility(db, reading)
    except Exception:  # noqa: BLE001 - the reading itself must still be saved
        logger.exception("Plausibility check failed for meter reading %s", reading.id)
    plausibility = (check.status, check.reason) if check is not None else (None, None)
    db.commit()
    notify_entity_changed(db, "meter_reading", reading.id, actor_email=actor.email)

    loaded = db.execute(
        select(MeterReading)
        .options(
            joinedload(MeterReading.meter),
            joinedload(MeterReading.connection).joinedload(ElectricityConnection.customer),
        )
        .where(MeterReading.id == reading.id)
    ).scalar_one()
    out = serialize_reading(loaded)
    out.plausibility_status, out.plausibility_reason = plausibility
    return out
