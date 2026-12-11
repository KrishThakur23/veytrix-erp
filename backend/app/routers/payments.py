from __future__ import annotations

import math
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal

from fastapi import APIRouter, Depends, Header, HTTPException, Query, status
from sqlalchemy import func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, joinedload, selectinload

from app.config import get_settings
from app.database import get_db
from app.models import (
    Customer,
    Payment,
    PaymentAllocation,
    PaymentMethod,
    PaymentStatus,
    ReconciliationBatch,
    User,
    UserRole,
)
from app.schemas import (
    PaginatedResponse,
    PaymentCreate,
    PaymentOut,
    PaymentReceiptOut,
    PaymentReverseRequest,
    ReconciliationBatchCreate,
    ReconciliationBatchOut,
    ReconciliationMethodSummary,
    ReconciliationReportOut,
)
from app.services.audit import record_audit
from app.services.auth import EMPLOYEE_READ_ROLES, ensure_customer_access, require_roles
from app.services.billing_engine import (
    money,
    record_customer_payment,
    reverse_customer_payment,
)
from app.services.codes import generate_next_code
from app.services.events_bus import event_bus
from app.services.metrics import payments_recorded_total
from app.services.queries import enrich_customers, serialize_payment
from app.services.sap_isu.hooks import notify_entity_changed

router = APIRouter(prefix="/api/v1/payments", tags=["Payments & Reconciliation"])

# Cash and cheques are collected at the counter; a customer cannot record those themselves.
CUSTOMER_SELF_SERVICE_METHODS = {PaymentMethod.online_upi, PaymentMethod.card, PaymentMethod.bank_transfer}


def _load_payment(db: Session, payment_id: int) -> Payment:
    payment = db.execute(
        select(Payment)
        .options(
            joinedload(Payment.customer),
            selectinload(Payment.allocations).joinedload(PaymentAllocation.bill),
        )
        .where(Payment.id == payment_id)
    ).scalar_one_or_none()
    if not payment:
        raise HTTPException(status_code=404, detail="Payment record not found.")
    return payment


@router.get("", response_model=PaginatedResponse[PaymentOut])
def list_payments(
    q: str | None = Query(default=None),
    customer_id: int | None = Query(default=None),
    payment_method: PaymentMethod | None = Query(default=None),
    payment_status: PaymentStatus | None = Query(default=None, alias="status"),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=200),
    db: Session = Depends(get_db),
    actor: User = Depends(require_roles(*EMPLOYEE_READ_ROLES, UserRole.customer)),
) -> PaginatedResponse[PaymentOut]:
    filters = []
    if payment_method is not None:
        filters.append(Payment.payment_method == payment_method)
    if payment_status is not None:
        filters.append(Payment.status == payment_status)
    if actor.role == UserRole.customer:
        if customer_id is not None:
            ensure_customer_access(actor, customer_id)
        filters.append(Payment.customer_id == actor.customer_id)
    elif customer_id is not None:
        filters.append(Payment.customer_id == customer_id)

    stmt = select(Payment).join(Customer, Payment.customer_id == Customer.id)
    count_stmt = select(func.count(Payment.id)).join(Customer, Payment.customer_id == Customer.id)

    if q and q.strip():
        pattern = f"%{q.strip()}%"
        filters.append(
            or_(
                Payment.receipt_number.ilike(pattern),
                Payment.reference_number.ilike(pattern),
                Customer.full_name.ilike(pattern),
                Customer.customer_code.ilike(pattern),
            )
        )

    total = int(db.execute(count_stmt.where(*filters)).scalar_one())
    total_pages = max(1, math.ceil(total / page_size))

    rows = list(
        db.execute(
            stmt.options(
                joinedload(Payment.customer),
                selectinload(Payment.allocations).joinedload(PaymentAllocation.bill),
            )
            .where(*filters)
            .order_by(Payment.paid_at.desc(), Payment.id.desc())
            .offset((page - 1) * page_size)
            .limit(page_size)
        ).scalars()
    )

    return PaginatedResponse(
        items=[serialize_payment(p) for p in rows],
        total=total,
        page=page,
        page_size=page_size,
        total_pages=total_pages,
    )


@router.post("", response_model=PaymentOut, status_code=status.HTTP_201_CREATED)
def create_payment(
    payload: PaymentCreate,
    idempotency_key_header: str | None = Header(default=None, alias="Idempotency-Key"),
    db: Session = Depends(get_db),
    actor: User = Depends(
        require_roles(UserRole.admin, UserRole.cashier, UserRole.billing_officer, UserRole.customer)
    ),
) -> PaymentOut:
    if actor.role == UserRole.customer:
        ensure_customer_access(actor, payload.customer_id)
        if payload.payment_method not in CUSTOMER_SELF_SERVICE_METHODS:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail="Customers can only pay online (UPI, card or bank transfer).",
            )
        if not (payload.reference_number and payload.reference_number.strip()):
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail="A payment reference number is required for online payments.",
            )

    effective_key = idempotency_key_header or payload.idempotency_key
    recorded_by = actor.full_name if actor.role == UserRole.customer else payload.recorded_by

    def _record() -> tuple[Payment, bool]:
        return record_customer_payment(
            db,
            customer_id=payload.customer_id,
            amount=payload.amount,
            payment_method=payload.payment_method,
            bill_id=payload.bill_id,
            allocate_excess_to_account=payload.allocate_excess_to_account,
            idempotency_key=effective_key,
            reference_number=payload.reference_number,
            recorded_by=recorded_by,
            notes=payload.notes,
            actor=actor,
        )

    try:
        payment, replayed = _record()
        if not replayed:
            db.commit()
    except IntegrityError:
        # Two concurrent requests raced on the same Idempotency-Key or receipt number.
        # Roll back and try once more: a duplicate key now replays the winner's payment
        # (or returns 409 if the parameters differ) instead of failing with a 500.
        db.rollback()
        try:
            payment, replayed = _record()
            if not replayed:
                db.commit()
        except IntegrityError as exc:
            db.rollback()
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="A conflicting payment was recorded at the same time. Please retry.",
            ) from exc

    if not replayed:
        notify_entity_changed(db, "payment", payment.id, actor_email=actor.email)
        payments_recorded_total.labels(method=payload.payment_method.value).inc()
        event_bus.publish(
            "payment_recorded",
            {
                "receipt_number": payment.receipt_number,
                "amount": str(payment.amount),
                "customer_id": payment.customer_id,
            },
        )
    return serialize_payment(_load_payment(db, payment.id))


def _compute_reconciliation(db: Session, period_start: date, period_end: date) -> ReconciliationReportOut:
    start_dt = datetime.combine(period_start, time.min, tzinfo=timezone.utc)
    end_dt = datetime.combine(period_end + timedelta(days=1), time.min, tzinfo=timezone.utc)
    rows = list(
        db.execute(
            select(Payment).where(Payment.paid_at >= start_dt, Payment.paid_at < end_dt)
        ).scalars()
    )

    by_method_map: dict[PaymentMethod, dict[str, object]] = {
        m: {
            "count": 0,
            "gross": Decimal("0.00"),
            "reversed": Decimal("0.00"),
        }
        for m in PaymentMethod
    }
    completed_count = 0
    reversed_count = 0
    total_collected = Decimal("0.00")
    total_reversed = Decimal("0.00")

    for p in rows:
        bucket = by_method_map[p.payment_method]
        amt = money(p.amount)
        bucket["count"] = int(bucket["count"]) + 1  # type: ignore[arg-type]
        bucket["gross"] = money(bucket["gross"]) + amt  # type: ignore[arg-type]
        total_collected += amt
        if p.status in (PaymentStatus.reversed, PaymentStatus.refunded):
            reversed_count += 1
            bucket["reversed"] = money(bucket["reversed"]) + amt  # type: ignore[arg-type]
            total_reversed += amt
        else:
            completed_count += 1

    net_settled = (total_collected - total_reversed).quantize(Decimal("0.01"))
    by_method = [
        ReconciliationMethodSummary(
            payment_method=m,
            payment_count=int(vals["count"]),  # type: ignore[arg-type]
            gross_collected=money(vals["gross"]),  # type: ignore[arg-type]
            reversed_amount=money(vals["reversed"]),  # type: ignore[arg-type]
            net_amount=(money(vals["gross"]) - money(vals["reversed"])).quantize(Decimal("0.01")),  # type: ignore[arg-type]
        )
        for m, vals in by_method_map.items()
    ]
    recent_batches = list(
        db.execute(
            select(ReconciliationBatch).order_by(ReconciliationBatch.created_at.desc()).limit(10)
        ).scalars()
    )
    return ReconciliationReportOut(
        period_start=period_start,
        period_end=period_end,
        total_collected=money(total_collected),
        total_reversed=money(total_reversed),
        net_settled=net_settled,
        completed_count=completed_count,
        reversed_count=reversed_count,
        by_method=by_method,
        recent_batches=[ReconciliationBatchOut.model_validate(b) for b in recent_batches],
    )


@router.get("/reconciliation", response_model=ReconciliationReportOut)
def get_reconciliation_report(
    period_start: date | None = Query(default=None),
    period_end: date | None = Query(default=None),
    db: Session = Depends(get_db),
    _actor: User = Depends(
        require_roles(UserRole.admin, UserRole.cashier, UserRole.billing_officer, UserRole.auditor)
    ),
) -> ReconciliationReportOut:
    today = date.today()
    start = period_start or today.replace(day=1)
    end = period_end or today
    return _compute_reconciliation(db, start, end)


@router.post("/reconciliation/batches", response_model=ReconciliationBatchOut, status_code=status.HTTP_201_CREATED)
def create_reconciliation_batch(
    payload: ReconciliationBatchCreate,
    db: Session = Depends(get_db),
    actor: User = Depends(require_roles(UserRole.admin, UserRole.cashier, UserRole.billing_officer)),
) -> ReconciliationBatchOut:
    report = _compute_reconciliation(db, payload.period_start, payload.period_end)
    batch_code = generate_next_code(
        db, ReconciliationBatch.batch_code, prefix=f"REC-{date.today().strftime('%Y%m')}"
    )
    batch = ReconciliationBatch(
        batch_code=batch_code,
        period_start=payload.period_start,
        period_end=payload.period_end,
        total_collected=report.total_collected,
        total_reversed=report.total_reversed,
        net_settled=report.net_settled,
        payment_count=report.completed_count + report.reversed_count,
        notes=payload.notes,
        reconciled_by_user_id=actor.id,
    )
    db.add(batch)
    db.flush()
    record_audit(
        db,
        actor=actor,
        action="payment.reconciled",
        entity_type="reconciliation_batch",
        entity_id=batch.id,
        entity_ref=batch.batch_code,
        summary=(
            f"Closed reconciliation batch {batch.batch_code} ({payload.period_start}..{payload.period_end}): "
            f"net ${batch.net_settled}"
        ),
        after_state={"net_settled": batch.net_settled, "payment_count": batch.payment_count},
    )
    db.commit()
    db.refresh(batch)
    return ReconciliationBatchOut.model_validate(batch)


@router.post("/{payment_id}/reverse", response_model=PaymentOut)
def reverse_payment(
    payment_id: int,
    payload: PaymentReverseRequest,
    db: Session = Depends(get_db),
    actor: User = Depends(require_roles(UserRole.admin, UserRole.billing_officer)),
) -> PaymentOut:
    payment = _load_payment(db, payment_id)
    reverse_customer_payment(
        db,
        payment,
        reason=payload.reason,
        refund=payload.refund,
        actor=actor,
    )
    db.commit()
    return serialize_payment(_load_payment(db, payment.id))


@router.get("/{payment_id}", response_model=PaymentOut)
def get_payment(
    payment_id: int,
    db: Session = Depends(get_db),
    actor: User = Depends(require_roles(*EMPLOYEE_READ_ROLES, UserRole.customer)),
) -> PaymentOut:
    payment = _load_payment(db, payment_id)
    if actor.role == UserRole.customer:
        ensure_customer_access(actor, payment.customer_id)
    return serialize_payment(payment)


@router.get("/{payment_id}/receipt", response_model=PaymentReceiptOut)
def get_payment_receipt(
    payment_id: int,
    db: Session = Depends(get_db),
    actor: User = Depends(require_roles(*EMPLOYEE_READ_ROLES, UserRole.customer)),
) -> PaymentReceiptOut:
    settings = get_settings()
    payment = _load_payment(db, payment_id)
    if actor.role == UserRole.customer:
        ensure_customer_access(actor, payment.customer_id)
    customer_out = enrich_customers(db, [payment.customer])[0]
    return PaymentReceiptOut(
        utility_name=settings.utility_name,
        utility_tax_id=settings.utility_tax_id,
        utility_address=settings.utility_address,
        payment=serialize_payment(payment),
        customer=customer_out,
        remaining_outstanding_balance=customer_out.outstanding_balance,
    )
