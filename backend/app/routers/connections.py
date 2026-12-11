from __future__ import annotations

import math
from datetime import datetime, timezone
from decimal import Decimal

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session, joinedload, selectinload

from app.database import get_db
from app.models import (
    ConnectionEvent,
    ConnectionEventType,
    ConnectionStatus,
    ConnectionType,
    Customer,
    CustomerStatus,
    ElectricityConnection,
    MeterStatus,
    TariffPlan,
    User,
    UserRole,
)
from app.schemas import (
    ConnectionActionRequest,
    ConnectionCreate,
    ConnectionDetailOut,
    ConnectionEventOut,
    ConnectionOut,
    ConnectionTariffChangeRequest,
    PaginatedResponse,
)
from app.services.audit import record_audit
from app.services.sap_isu.hooks import notify_entity_changed
from app.services.auth import EMPLOYEE_READ_ROLES, ensure_customer_access, require_roles
from app.services.codes import generate_next_code
from app.services.queries import serialize_connection

router = APIRouter(prefix="/api/v1/connections", tags=["Connections"])


def _load_connection(db: Session, connection_id: int) -> ElectricityConnection:
    conn = db.execute(
        select(ElectricityConnection)
        .options(
            joinedload(ElectricityConnection.customer),
            joinedload(ElectricityConnection.tariff_plan),
            selectinload(ElectricityConnection.meters),
            selectinload(ElectricityConnection.events),
        )
        .where(ElectricityConnection.id == connection_id)
    ).scalar_one_or_none()
    if not conn:
        raise HTTPException(status_code=404, detail="Electricity connection not found.")
    return conn


@router.get("", response_model=PaginatedResponse[ConnectionOut])
def list_connections(
    q: str | None = Query(default=None),
    connection_type: ConnectionType | None = Query(default=None),
    connection_status: ConnectionStatus | None = Query(default=None, alias="status"),
    feeder_zone: str | None = Query(default=None),
    customer_id: int | None = Query(default=None),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=200),
    db: Session = Depends(get_db),
    actor: User = Depends(require_roles(*EMPLOYEE_READ_ROLES, UserRole.customer)),
) -> PaginatedResponse[ConnectionOut]:
    filters = []
    if connection_type is not None:
        filters.append(ElectricityConnection.connection_type == connection_type)
    if connection_status is not None:
        filters.append(ElectricityConnection.status == connection_status)
    if feeder_zone:
        filters.append(ElectricityConnection.feeder_zone == feeder_zone)

    if actor.role == UserRole.customer:
        if customer_id is not None:
            ensure_customer_access(actor, customer_id)
        filters.append(ElectricityConnection.customer_id == actor.customer_id)
    elif customer_id is not None:
        filters.append(ElectricityConnection.customer_id == customer_id)

    base_stmt = select(ElectricityConnection).join(Customer)
    count_stmt = select(func.count(ElectricityConnection.id)).join(Customer)

    if q and q.strip():
        pattern = f"%{q.strip()}%"
        search_filter = or_(
            ElectricityConnection.account_number.ilike(pattern),
            ElectricityConnection.service_address.ilike(pattern),
            ElectricityConnection.feeder_zone.ilike(pattern),
            Customer.full_name.ilike(pattern),
            Customer.customer_code.ilike(pattern),
        )
        filters.append(search_filter)

    total = int(db.execute(count_stmt.where(*filters)).scalar_one())
    total_pages = max(1, math.ceil(total / page_size))

    rows = list(
        db.execute(
            base_stmt.options(
                joinedload(ElectricityConnection.customer),
                joinedload(ElectricityConnection.tariff_plan),
                selectinload(ElectricityConnection.meters),
            )
            .where(*filters)
            .order_by(ElectricityConnection.id.desc())
            .offset((page - 1) * page_size)
            .limit(page_size)
        ).scalars()
    )

    return PaginatedResponse(
        items=[serialize_connection(row) for row in rows],
        total=total,
        page=page,
        page_size=page_size,
        total_pages=total_pages,
    )


@router.post("", response_model=ConnectionOut, status_code=status.HTTP_201_CREATED)
def create_connection(
    payload: ConnectionCreate,
    db: Session = Depends(get_db),
    actor: User = Depends(require_roles(UserRole.admin, UserRole.billing_officer)),
) -> ConnectionOut:
    customer = db.get(Customer, payload.customer_id)
    if not customer:
        raise HTTPException(status_code=404, detail="Customer not found.")
    if customer.account_status == CustomerStatus.closed:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Cannot create a connection for a closed customer account.",
        )

    if payload.tariff_plan_id is not None:
        tariff = db.get(TariffPlan, payload.tariff_plan_id)
        if not tariff or not tariff.is_active:
            raise HTTPException(status_code=404, detail="Active tariff plan not found.")
        if tariff.connection_type != payload.connection_type:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail=(
                    f"Tariff {tariff.code} is for {tariff.connection_type.value} connections, "
                    f"not {payload.connection_type.value}."
                ),
            )
    else:
        tariff = db.execute(
            select(TariffPlan)
            .where(
                TariffPlan.connection_type == payload.connection_type,
                TariffPlan.is_active.is_(True),
            )
            .order_by(TariffPlan.is_default.desc(), TariffPlan.version.desc(), TariffPlan.id.asc())
            .limit(1)
        ).scalar_one_or_none()
        if not tariff:
            raise HTTPException(
                status_code=404,
                detail=f"No active tariff plan configured for {payload.connection_type.value}.",
            )

    now = datetime.now(timezone.utc)
    account_number = generate_next_code(db, ElectricityConnection.account_number, prefix="CONN")
    conn = ElectricityConnection(
        account_number=account_number,
        customer_id=customer.id,
        tariff_plan_id=tariff.id,
        connection_type=payload.connection_type,
        service_address=payload.service_address.strip(),
        feeder_zone=payload.feeder_zone.strip(),
        sanctioned_load_kw=payload.sanctioned_load_kw,
        status=payload.status,
        connected_at=now if payload.status == ConnectionStatus.active else None,
    )
    db.add(conn)
    db.flush()

    db.add(
        ConnectionEvent(
            connection_id=conn.id,
            event_type=ConnectionEventType.created,
            previous_status=None,
            new_status=conn.status.value,
            reason="New electricity connection provisioned",
            actor_email=actor.email,
            occurred_at=now,
        )
    )
    record_audit(
        db,
        actor=actor,
        action="connection.created",
        entity_type="connection",
        entity_id=conn.id,
        entity_ref=conn.account_number,
        customer_id=customer.id,
        summary=f"Provisioned {conn.connection_type.value} connection {conn.account_number} ({tariff.code})",
        after_state={"account_number": conn.account_number, "tariff": tariff.code, "feeder_zone": conn.feeder_zone},
    )
    db.commit()
    notify_entity_changed(db, "connection", conn.id, actor_email=actor.email)
    return serialize_connection(_load_connection(db, conn.id))


@router.get("/{connection_id}", response_model=ConnectionDetailOut)
def get_connection(
    connection_id: int,
    db: Session = Depends(get_db),
    actor: User = Depends(require_roles(*EMPLOYEE_READ_ROLES, UserRole.customer)),
) -> ConnectionDetailOut:
    conn = _load_connection(db, connection_id)
    if actor.role == UserRole.customer:
        ensure_customer_access(actor, conn.customer_id)
    base = serialize_connection(conn)
    return ConnectionDetailOut(
        **base.model_dump(),
        events=[ConnectionEventOut.model_validate(e) for e in conn.events],
    )


@router.post("/{connection_id}/disconnect", response_model=ConnectionDetailOut)
def disconnect_connection(
    connection_id: int,
    payload: ConnectionActionRequest,
    db: Session = Depends(get_db),
    actor: User = Depends(
        require_roles(UserRole.admin, UserRole.billing_officer, UserRole.field_technician)
    ),
) -> ConnectionDetailOut:
    conn = _load_connection(db, connection_id)
    if conn.status == ConnectionStatus.disconnected:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Connection {conn.account_number} is already disconnected.",
        )
    if conn.status == ConnectionStatus.closed:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Cannot disconnect a permanently closed connection.",
        )

    now = datetime.now(timezone.utc)
    prev = conn.status.value
    conn.status = ConnectionStatus.disconnected
    conn.disconnected_at = now
    conn.disconnection_reason = payload.reason.strip()
    db.add(
        ConnectionEvent(
            connection_id=conn.id,
            event_type=ConnectionEventType.disconnected,
            previous_status=prev,
            new_status=ConnectionStatus.disconnected.value,
            reason=payload.reason.strip(),
            notes=payload.notes,
            actor_email=actor.email,
            occurred_at=now,
        )
    )
    record_audit(
        db,
        actor=actor,
        action="connection.disconnected",
        entity_type="connection",
        entity_id=conn.id,
        entity_ref=conn.account_number,
        customer_id=conn.customer_id,
        summary=f"Disconnected {conn.account_number}: {payload.reason.strip()}",
        before_state={"status": prev},
        after_state={"status": ConnectionStatus.disconnected.value, "reason": payload.reason.strip()},
    )
    db.commit()
    return get_connection(connection_id, db, actor)


@router.post("/{connection_id}/reconnect", response_model=ConnectionDetailOut)
def reconnect_connection(
    connection_id: int,
    payload: ConnectionActionRequest,
    db: Session = Depends(get_db),
    actor: User = Depends(
        require_roles(UserRole.admin, UserRole.billing_officer, UserRole.field_technician)
    ),
) -> ConnectionDetailOut:
    conn = _load_connection(db, connection_id)
    if conn.status == ConnectionStatus.active:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Connection {conn.account_number} is already active.",
        )
    if conn.status == ConnectionStatus.closed:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Cannot reconnect a permanently closed connection.",
        )

    now = datetime.now(timezone.utc)
    prev = conn.status.value
    conn.status = ConnectionStatus.active
    conn.reconnected_at = now
    conn.connected_at = conn.connected_at or now
    conn.disconnection_reason = None

    notes = payload.notes or ""
    if payload.apply_reconnection_fee and prev == ConnectionStatus.disconnected.value:
        fee = conn.tariff_plan.reconnection_fee
        conn.pending_reconnection_fee = (conn.pending_reconnection_fee + fee).quantize(Decimal("0.01"))
        notes = f"{notes} Reconnection fee ${fee:.2f} queued for next invoice.".strip()

    db.add(
        ConnectionEvent(
            connection_id=conn.id,
            event_type=(
                ConnectionEventType.reconnected
                if prev == ConnectionStatus.disconnected.value
                else ConnectionEventType.activated
            ),
            previous_status=prev,
            new_status=ConnectionStatus.active.value,
            reason=payload.reason.strip(),
            notes=notes or None,
            actor_email=actor.email,
            occurred_at=now,
        )
    )
    record_audit(
        db,
        actor=actor,
        action="connection.reconnected",
        entity_type="connection",
        entity_id=conn.id,
        entity_ref=conn.account_number,
        customer_id=conn.customer_id,
        summary=f"Reconnected {conn.account_number}: {payload.reason.strip()}",
        before_state={"status": prev},
        after_state={"status": ConnectionStatus.active.value, "pending_reconnection_fee": conn.pending_reconnection_fee},
    )
    db.commit()
    return get_connection(connection_id, db, actor)


@router.post("/{connection_id}/close", response_model=ConnectionDetailOut)
def close_connection(
    connection_id: int,
    payload: ConnectionActionRequest,
    db: Session = Depends(get_db),
    actor: User = Depends(require_roles(UserRole.admin, UserRole.billing_officer)),
) -> ConnectionDetailOut:
    conn = _load_connection(db, connection_id)
    if conn.status == ConnectionStatus.closed:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail="Connection is already closed."
        )

    now = datetime.now(timezone.utc)
    prev = conn.status.value
    conn.status = ConnectionStatus.closed

    active_meters = [m for m in conn.meters if m.status == MeterStatus.active]
    for meter in active_meters:
        meter.status = MeterStatus.in_stock
        meter.connection_id = None
        meter.removed_at = now

    db.add(
        ConnectionEvent(
            connection_id=conn.id,
            event_type=ConnectionEventType.closed,
            previous_status=prev,
            new_status=ConnectionStatus.closed.value,
            reason=payload.reason.strip(),
            notes=payload.notes,
            actor_email=actor.email,
            occurred_at=now,
        )
    )
    record_audit(
        db,
        actor=actor,
        action="connection.closed",
        entity_type="connection",
        entity_id=conn.id,
        entity_ref=conn.account_number,
        customer_id=conn.customer_id,
        summary=f"Closed connection {conn.account_number}: {payload.reason.strip()}",
        before_state={"status": prev},
        after_state={"status": ConnectionStatus.closed.value},
    )
    db.commit()
    return get_connection(connection_id, db, actor)


@router.patch("/{connection_id}/tariff", response_model=ConnectionDetailOut)
def change_connection_tariff(
    connection_id: int,
    payload: ConnectionTariffChangeRequest,
    db: Session = Depends(get_db),
    actor: User = Depends(require_roles(UserRole.admin, UserRole.billing_officer)),
) -> ConnectionDetailOut:
    conn = _load_connection(db, connection_id)
    new_tariff = db.get(TariffPlan, payload.tariff_plan_id)
    if not new_tariff or not new_tariff.is_active:
        raise HTTPException(status_code=404, detail="Active tariff plan not found.")
    if new_tariff.connection_type != conn.connection_type:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=(
                f"Tariff {new_tariff.code} is for {new_tariff.connection_type.value} "
                f"connections, not {conn.connection_type.value}."
            ),
        )
    old_code = conn.tariff_plan.code if conn.tariff_plan else "None"
    conn.tariff_plan_id = new_tariff.id
    db.add(
        ConnectionEvent(
            connection_id=conn.id,
            event_type=ConnectionEventType.tariff_changed,
            previous_status=old_code,
            new_status=new_tariff.code,
            reason=f"Tariff switched from {old_code} to {new_tariff.code}",
            notes=payload.notes,
            actor_email=actor.email,
            occurred_at=datetime.now(timezone.utc),
        )
    )
    record_audit(
        db,
        actor=actor,
        action="connection.tariff_changed",
        entity_type="connection",
        entity_id=conn.id,
        entity_ref=conn.account_number,
        customer_id=conn.customer_id,
        summary=f"Changed tariff on {conn.account_number} from {old_code} to {new_tariff.code}",
        before_state={"tariff_code": old_code},
        after_state={"tariff_code": new_tariff.code},
    )
    db.commit()
    return get_connection(connection_id, db, actor)
