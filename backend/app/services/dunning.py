"""FI-CA style dunning procedure for overdue invoices.

A dunning run looks at every open bill past its due date and assigns the dunning level
its days overdue have reached (configurable thresholds):

    level 1  payment reminder
    level 2  final notice
    level 3  disconnection request -> a disconnection field work order

One ``DunningNotice`` is written per bill and level, so repeating a run is harmless. A
bill that jumps straight to a higher level only gets the notice for that level. Notices
of bills that have since been paid or voided are marked cleared.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload

from app.config import Settings, get_settings
from app.models import (
    Bill,
    BillStatus,
    ConnectionStatus,
    DunningNotice,
    DunningNoticeStatus,
    FieldWorkOrder,
    User,
    WorkOrderPriority,
    WorkOrderStatus,
    WorkOrderType,
)
from app.services.audit import record_audit
from app.services.billing_engine import mark_overdue_bills, money
from app.services.codes import format_code, next_code_sequence

LEVEL_LABELS = {1: "payment_reminder", 2: "final_notice", 3: "disconnection_request"}
OPEN_BILL_STATUSES = (BillStatus.unpaid, BillStatus.partially_paid, BillStatus.overdue)
OPEN_WORK_ORDER_STATUSES = (WorkOrderStatus.open, WorkOrderStatus.assigned, WorkOrderStatus.in_progress)


@dataclass
class DunningRunResult:
    run_reference: str
    as_of_date: date
    bills_evaluated: int = 0
    notices: list[DunningNotice] = field(default_factory=list)
    notices_by_level: dict[int, int] = field(default_factory=lambda: {1: 0, 2: 0, 3: 0})
    work_orders_created: list[FieldWorkOrder] = field(default_factory=list)
    cleared_notices: int = 0


def level_thresholds(settings: Settings) -> list[tuple[int, int]]:
    """[(level, min days overdue)] in ascending order; misordered config is sorted."""
    days = sorted(
        [
            max(1, settings.dunning_level1_days),
            max(1, settings.dunning_level2_days),
            max(1, settings.dunning_level3_days),
        ]
    )
    return [(1, days[0]), (2, days[1]), (3, days[2])]


def dunning_level_for(days_overdue: int, settings: Settings) -> int:
    level = 0
    for lvl, min_days in level_thresholds(settings):
        if days_overdue >= min_days:
            level = lvl
    return level


def _open_disconnection_order(db: Session, connection_id: int) -> FieldWorkOrder | None:
    return db.execute(
        select(FieldWorkOrder)
        .where(
            FieldWorkOrder.connection_id == connection_id,
            FieldWorkOrder.request_type == WorkOrderType.disconnection,
            FieldWorkOrder.status.in_(OPEN_WORK_ORDER_STATUSES),
        )
        .order_by(FieldWorkOrder.id.desc())
        .limit(1)
    ).scalar_one_or_none()


def run_dunning(
    db: Session,
    *,
    actor: User | None,
    as_of_date: date | None = None,
    settings: Settings | None = None,
) -> DunningRunResult:
    """Run the dunning procedure. The caller commits."""
    settings = settings or get_settings()
    as_of = as_of_date or date.today()
    now = datetime.now(timezone.utc)
    run_reference = f"DUNRUN-{now.strftime('%Y%m%d%H%M%S%f')}"
    result = DunningRunResult(run_reference=run_reference, as_of_date=as_of)
    min_amount = money(Decimal(str(settings.dunning_min_amount)))

    # Reuse the billing engine's overdue sweep so bill statuses stay consistent.
    mark_overdue_bills(db, as_of)

    # Clear notices whose bill no longer needs dunning.
    for notice in db.execute(
        select(DunningNotice)
        .options(joinedload(DunningNotice.bill))
        .where(DunningNotice.status == DunningNoticeStatus.issued)
    ).scalars():
        bill = notice.bill
        if bill.status in (BillStatus.paid, BillStatus.void) or bill.balance_due <= Decimal("0.00"):
            notice.status = DunningNoticeStatus.cleared
            notice.cleared_at = now
            result.cleared_notices += 1

    bills = list(
        db.execute(
            select(Bill)
            .options(joinedload(Bill.connection))
            .where(
                Bill.status.in_(OPEN_BILL_STATUSES),
                Bill.due_date < as_of,
                Bill.balance_due >= min_amount,
            )
            .order_by(Bill.due_date.asc(), Bill.id.asc())
        ).scalars()
    )
    prefix = f"DUN-{as_of.strftime('%Y%m')}"
    seq = next_code_sequence(db, DunningNotice.notice_number, prefix=prefix)

    for bill in bills:
        result.bills_evaluated += 1
        days_overdue = (as_of - bill.due_date).days
        target = dunning_level_for(days_overdue, settings)
        if target == 0:
            continue
        existing_levels = set(
            db.execute(select(DunningNotice.dunning_level).where(DunningNotice.bill_id == bill.id)).scalars()
        )
        if existing_levels and max(existing_levels) >= target:
            continue

        notice = DunningNotice(
            notice_number=format_code(prefix, seq),
            bill_id=bill.id,
            customer_id=bill.customer_id,
            connection_id=bill.connection_id,
            dunning_level=target,
            level_label=LEVEL_LABELS[target],
            days_overdue=days_overdue,
            amount_due=money(bill.balance_due),
            status=DunningNoticeStatus.issued,
            run_reference=run_reference,
            issued_by_email=actor.email if actor else None,
            issued_at=now,
        )
        seq += 1
        db.add(notice)
        db.flush()

        if target == 3:
            conn = bill.connection
            work_order = _open_disconnection_order(db, bill.connection_id)
            if work_order is None and conn is not None and conn.status == ConnectionStatus.active:
                wo_prefix = f"WO-{now.strftime('%Y%m')}"
                work_order = FieldWorkOrder(
                    work_order_number=format_code(
                        wo_prefix, next_code_sequence(db, FieldWorkOrder.work_order_number, prefix=wo_prefix)
                    ),
                    customer_id=bill.customer_id,
                    connection_id=bill.connection_id,
                    request_type=WorkOrderType.disconnection,
                    priority=WorkOrderPriority.high,
                    status=WorkOrderStatus.open,
                    title=f"Dunning disconnection: {conn.account_number} ({bill.invoice_number})",
                    description=(
                        f"Dunning level 3 for invoice {bill.invoice_number}: {money(bill.balance_due)} "
                        f"outstanding, {days_overdue} days past due (notice {notice.notice_number}). "
                        "Confirm the balance is still unpaid before disconnecting."
                    ),
                    source="dunning",
                    created_by_user_id=actor.id if actor else None,
                )
                db.add(work_order)
                db.flush()
                result.work_orders_created.append(work_order)
                record_audit(
                    db,
                    actor=actor,
                    action="work_order.created",
                    entity_type="field_work_order",
                    entity_id=work_order.id,
                    entity_ref=work_order.work_order_number,
                    customer_id=bill.customer_id,
                    summary=f"Dunning created disconnection work order {work_order.work_order_number}",
                    after_state={"type": "disconnection", "bill": bill.invoice_number, "notice": notice.notice_number},
                )
            if work_order is not None:
                notice.work_order_id = work_order.id

        result.notices.append(notice)
        result.notices_by_level[target] += 1

    db.flush()
    return result
