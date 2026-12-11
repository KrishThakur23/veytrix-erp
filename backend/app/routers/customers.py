from __future__ import annotations

import math

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, joinedload, selectinload

from app.database import get_db
from app.models import (
    AnomalyAlert,
    AuditLog,
    Bill,
    Customer,
    CustomerStatus,
    ElectricityConnection,
    FieldWorkOrder,
    Meter,
    Payment,
    PaymentAllocation,
    User,
    UserRole,
)
from app.schemas import (
    AuditLogOut,
    CustomerAccountSummaryOut,
    CustomerCreate,
    CustomerOut,
    CustomerUpdate,
    PaginatedResponse,
)
from app.services.audit import record_audit
from app.services.sap_isu.hooks import notify_entity_changed
from app.services.auth import EMPLOYEE_READ_ROLES, ensure_customer_access, require_roles
from app.services.codes import generate_next_code
from app.services.queries import (
    enrich_customers,
    serialize_anomaly,
    serialize_bill,
    serialize_connection,
    serialize_meter,
    serialize_payment,
    serialize_work_order,
)

router = APIRouter(prefix="/api/v1/customers", tags=["Customers"])


@router.get("", response_model=PaginatedResponse[CustomerOut])
def list_customers(
    q: str | None = Query(default=None, description="Search by code, name, email, phone, or city"),
    account_status: CustomerStatus | None = Query(default=None),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=200),
    db: Session = Depends(get_db),
    _actor: User = Depends(require_roles(*EMPLOYEE_READ_ROLES)),
) -> PaginatedResponse[CustomerOut]:
    filters = []
    if q and q.strip():
        pattern = f"%{q.strip()}%"
        filters.append(
            or_(
                Customer.customer_code.ilike(pattern),
                Customer.full_name.ilike(pattern),
                Customer.email.ilike(pattern),
                Customer.phone.ilike(pattern),
                Customer.city.ilike(pattern),
            )
        )
    if account_status is not None:
        filters.append(Customer.account_status == account_status)

    total = int(
        db.execute(select(func.count(Customer.id)).where(*filters)).scalar_one()
    )
    total_pages = max(1, math.ceil(total / page_size))

    rows = list(
        db.execute(
            select(Customer)
            .where(*filters)
            .order_by(Customer.id.desc())
            .offset((page - 1) * page_size)
            .limit(page_size)
        ).scalars()
    )

    return PaginatedResponse(
        items=enrich_customers(db, rows),
        total=total,
        page=page,
        page_size=page_size,
        total_pages=total_pages,
    )


@router.post("", response_model=CustomerOut, status_code=status.HTTP_201_CREATED)
def create_customer(
    payload: CustomerCreate,
    db: Session = Depends(get_db),
    actor: User = Depends(require_roles(UserRole.admin, UserRole.billing_officer, UserRole.cashier)),
) -> CustomerOut:
    existing_email = db.execute(
        select(Customer.id).where(Customer.email == payload.email)
    ).scalar_one_or_none()
    if existing_email is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"A customer with email {payload.email} already exists.",
        )

    if payload.national_id:
        existing_nid = db.execute(
            select(Customer.id).where(Customer.national_id == payload.national_id)
        ).scalar_one_or_none()
        if existing_nid is not None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"A customer with ID {payload.national_id} already exists.",
            )

    code = generate_next_code(db, Customer.customer_code, prefix="CUST")
    customer = Customer(
        customer_code=code,
        full_name=payload.full_name.strip(),
        email=payload.email,
        phone=payload.phone.strip(),
        national_id=payload.national_id.strip() if payload.national_id else None,
        address=payload.address.strip(),
        city=payload.city.strip(),
        postal_code=payload.postal_code.strip(),
        notes=payload.notes,
    )
    db.add(customer)
    try:
        db.flush()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Customer email or ID conflicts with an existing record.",
        ) from exc

    record_audit(
        db,
        actor=actor,
        action="customer.created",
        entity_type="customer",
        entity_id=customer.id,
        entity_ref=customer.customer_code,
        customer_id=customer.id,
        summary=f"Registered customer {customer.customer_code} ({customer.full_name})",
        after_state={"customer_code": customer.customer_code, "email": customer.email, "city": customer.city},
    )
    db.commit()
    notify_entity_changed(db, "customer", customer.id, actor_email=actor.email)
    db.refresh(customer)
    return enrich_customers(db, [customer])[0]


@router.get("/{customer_id}", response_model=CustomerAccountSummaryOut)
def get_customer_account(
    customer_id: int,
    db: Session = Depends(get_db),
    actor: User = Depends(require_roles(*EMPLOYEE_READ_ROLES, UserRole.customer)),
) -> CustomerAccountSummaryOut:
    if actor.role == UserRole.customer:
        ensure_customer_access(actor, customer_id)

    customer = db.get(Customer, customer_id)
    if not customer:
        raise HTTPException(status_code=404, detail="Customer not found.")

    connections = list(
        db.execute(
            select(ElectricityConnection)
            .options(
                joinedload(ElectricityConnection.customer),
                joinedload(ElectricityConnection.tariff_plan),
                selectinload(ElectricityConnection.meters),
            )
            .where(ElectricityConnection.customer_id == customer_id)
            .order_by(ElectricityConnection.id.desc())
        ).scalars()
    )
    conn_ids = [c.id for c in connections]

    meters: list[Meter] = []
    anomalies: list[AnomalyAlert] = []
    if conn_ids:
        meters = list(
            db.execute(
                select(Meter)
                .options(joinedload(Meter.connection).joinedload(ElectricityConnection.customer))
                .where(Meter.connection_id.in_(conn_ids))
                .order_by(Meter.id.desc())
            ).scalars()
        )
        anomalies = list(
            db.execute(
                select(AnomalyAlert)
                .options(
                    joinedload(AnomalyAlert.connection).joinedload(ElectricityConnection.customer),
                    joinedload(AnomalyAlert.meter),
                )
                .where(AnomalyAlert.connection_id.in_(conn_ids))
                .order_by(AnomalyAlert.detected_at.desc())
            ).scalars()
        )

    bills = list(
        db.execute(
            select(Bill)
            .options(
                joinedload(Bill.customer),
                joinedload(Bill.connection),
                joinedload(Bill.tariff_plan),
                joinedload(Bill.meter_reading),
                selectinload(Bill.line_items),
                selectinload(Bill.adjustments),
            )
            .where(Bill.customer_id == customer_id)
            .order_by(Bill.issue_date.desc(), Bill.id.desc())
        ).scalars()
    )

    payments = list(
        db.execute(
            select(Payment)
            .options(
                joinedload(Payment.customer),
                selectinload(Payment.allocations).joinedload(PaymentAllocation.bill),
            )
            .where(Payment.customer_id == customer_id)
            .order_by(Payment.paid_at.desc(), Payment.id.desc())
        ).scalars()
    )

    work_orders = list(
        db.execute(
            select(FieldWorkOrder)
            .options(
                joinedload(FieldWorkOrder.customer),
                joinedload(FieldWorkOrder.connection),
                joinedload(FieldWorkOrder.meter),
                joinedload(FieldWorkOrder.assigned_technician),
            )
            .where(FieldWorkOrder.customer_id == customer_id)
            .order_by(FieldWorkOrder.created_at.desc())
        ).scalars()
    )

    audit_logs = []
    if actor.role != UserRole.customer:
        audit_logs = list(
            db.execute(
                select(AuditLog)
                .where(AuditLog.customer_id == customer_id)
                .order_by(AuditLog.created_at.desc())
                .limit(50)
            ).scalars()
        )

    return CustomerAccountSummaryOut(
        customer=enrich_customers(db, [customer])[0],
        connections=[serialize_connection(c) for c in connections],
        meters=[serialize_meter(m) for m in meters],
        bills=[serialize_bill(b) for b in bills],
        payments=[serialize_payment(p) for p in payments],
        work_orders=[serialize_work_order(w) for w in work_orders],
        anomalies=[serialize_anomaly(a) for a in anomalies],
        audit_logs=[AuditLogOut.model_validate(l) for l in audit_logs],
    )


@router.patch("/{customer_id}", response_model=CustomerOut)
def update_customer(
    customer_id: int,
    payload: CustomerUpdate,
    db: Session = Depends(get_db),
    actor: User = Depends(require_roles(UserRole.admin, UserRole.billing_officer)),
) -> CustomerOut:
    customer = db.get(Customer, customer_id)
    if not customer:
        raise HTTPException(status_code=404, detail="Customer not found.")

    update_data = payload.model_dump(exclude_unset=True)
    before = {k: getattr(customer, k) for k in update_data}
    if "email" in update_data and update_data["email"] is not None:
        update_data["email"] = update_data["email"].strip().lower()
    for field, value in update_data.items():
        setattr(customer, field, value)

    record_audit(
        db,
        actor=actor,
        action="customer.updated",
        entity_type="customer",
        entity_id=customer.id,
        entity_ref=customer.customer_code,
        customer_id=customer.id,
        summary=f"Updated customer {customer.customer_code}",
        before_state=before,
        after_state=update_data,
    )

    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Updated email or national ID conflicts with another customer.",
        ) from exc
    db.refresh(customer)
    return enrich_customers(db, [customer])[0]
