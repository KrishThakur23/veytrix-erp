from __future__ import annotations

from decimal import Decimal, ROUND_HALF_UP

from fastapi import APIRouter, Depends, Query
from sqlalchemy import case, func, select
from sqlalchemy.orm import Session

from app.database import get_db
from app.models import (
    AnomalyAlert,
    AnomalyStatus,
    Bill,
    BillStatus,
    ConnectionStatus,
    ConnectionType,
    Customer,
    CustomerStatus,
    ElectricityConnection,
    FieldWorkOrder,
    Meter,
    MeterReading,
    MeterStatus,
    User,
    WorkOrderStatus,
)
from app.schemas import ConnectionTypeMetric, DashboardSummaryOut
from app.services.auth import EMPLOYEE_READ_ROLES, require_roles

router = APIRouter(prefix="/api/v1/dashboard", tags=["Dashboard"])


def _d(value: object) -> Decimal:
    return Decimal(str(value or 0)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


@router.get("/summary", response_model=DashboardSummaryOut)
def get_dashboard_summary(
    feeder_zone: str | None = Query(default=None),
    connection_type: ConnectionType | None = Query(default=None),
    billing_period: str | None = Query(default=None),
    tariff_plan_id: int | None = Query(default=None),
    db: Session = Depends(get_db),
    _actor: User = Depends(require_roles(*EMPLOYEE_READ_ROLES)),
) -> DashboardSummaryOut:
    conn_filters = []
    if feeder_zone:
        conn_filters.append(ElectricityConnection.feeder_zone == feeder_zone)
    if connection_type is not None:
        conn_filters.append(ElectricityConnection.connection_type == connection_type)
    if tariff_plan_id is not None:
        conn_filters.append(ElectricityConnection.tariff_plan_id == tariff_plan_id)

    cust_row = db.execute(
        select(
            func.count(Customer.id).label("total"),
            func.coalesce(
                func.sum(case((Customer.account_status == CustomerStatus.active, 1), else_=0)), 0
            ).label("active"),
        )
    ).one()

    conn_row = db.execute(
        select(
            func.count(ElectricityConnection.id).label("total"),
            func.coalesce(
                func.sum(case((ElectricityConnection.status == ConnectionStatus.active, 1), else_=0)),
                0,
            ).label("active"),
            func.coalesce(
                func.sum(
                    case((ElectricityConnection.status == ConnectionStatus.disconnected, 1), else_=0)
                ),
                0,
            ).label("disconnected"),
        ).where(*conn_filters)
    ).one()

    meter_row = db.execute(
        select(
            func.count(Meter.id).label("total"),
            func.coalesce(
                func.sum(case((Meter.status == MeterStatus.active, 1), else_=0)), 0
            ).label("active"),
            func.coalesce(
                func.sum(case((Meter.status == MeterStatus.faulty, 1), else_=0)), 0
            ).label("faulty"),
        )
    ).one()

    reading_filters = list(conn_filters)
    if billing_period:
        reading_filters.append(MeterReading.billing_period == billing_period)

    unbilled_readings_count = int(
        db.execute(
            select(func.count(MeterReading.id))
            .join(ElectricityConnection, MeterReading.connection_id == ElectricityConnection.id)
            .where(MeterReading.is_billed.is_(False), *reading_filters)
        ).scalar_one()
    )

    total_consumption_kwh = _d(
        db.execute(
            select(func.coalesce(func.sum(MeterReading.consumption_kwh), 0))
            .join(ElectricityConnection, MeterReading.connection_id == ElectricityConnection.id)
            .where(*reading_filters)
        ).scalar_one()
    )

    bill_filters = list(conn_filters)
    if billing_period:
        bill_filters.append(Bill.billing_period == billing_period)

    bill_row = db.execute(
        select(
            func.coalesce(
                func.sum(case((Bill.status != BillStatus.void, Bill.total_amount), else_=0)), 0
            ).label("billed"),
            func.coalesce(
                func.sum(case((Bill.status != BillStatus.void, Bill.amount_paid), else_=0)), 0
            ).label("collected"),
            func.coalesce(
                func.sum(case((Bill.status != BillStatus.void, Bill.balance_due), else_=0)), 0
            ).label("outstanding"),
            func.coalesce(
                func.sum(case((Bill.status == BillStatus.overdue, 1), else_=0)), 0
            ).label("overdue_count"),
            func.coalesce(
                func.sum(case((Bill.status == BillStatus.overdue, Bill.balance_due), else_=0)), 0
            ).label("overdue_amount"),
        )
        .select_from(Bill)
        .join(ElectricityConnection, Bill.connection_id == ElectricityConnection.id)
        .where(*bill_filters)
    ).one()

    total_billed = _d(bill_row.billed)
    total_collected = _d(bill_row.collected)
    total_outstanding = _d(bill_row.outstanding)
    overdue_amount = _d(bill_row.overdue_amount)
    collection_rate = (
        ((total_collected / total_billed) * Decimal("100")).quantize(
            Decimal("0.01"), rounding=ROUND_HALF_UP
        )
        if total_billed > Decimal("0.00")
        else Decimal("0.00")
    )

    open_anomaly_alerts = int(
        db.execute(
            select(func.count(AnomalyAlert.id))
            .join(ElectricityConnection, AnomalyAlert.connection_id == ElectricityConnection.id)
            .where(
                AnomalyAlert.status.in_([AnomalyStatus.open, AnomalyStatus.investigating]),
                *conn_filters,
            )
        ).scalar_one()
    )

    pending_work_orders = int(
        db.execute(
            select(func.count(FieldWorkOrder.id)).where(
                FieldWorkOrder.status.in_(
                    [WorkOrderStatus.open, WorkOrderStatus.assigned, WorkOrderStatus.in_progress]
                )
            )
        ).scalar_one()
    )

    feeder_zones = list(
        db.execute(
            select(ElectricityConnection.feeder_zone)
            .distinct()
            .order_by(ElectricityConnection.feeder_zone.asc())
        ).scalars()
    )

    conn_counts_by_type = {
        row.connection_type: int(row.cnt)
        for row in db.execute(
            select(
                ElectricityConnection.connection_type,
                func.count(ElectricityConnection.id).label("cnt"),
            )
            .where(*conn_filters)
            .group_by(ElectricityConnection.connection_type)
        ).all()
    }

    bill_stats_by_type = {
        row.connection_type: row
        for row in db.execute(
            select(
                ElectricityConnection.connection_type,
                func.coalesce(
                    func.sum(case((Bill.status != BillStatus.void, Bill.consumption_kwh), else_=0)), 0
                ).label("kwh"),
                func.coalesce(
                    func.sum(case((Bill.status != BillStatus.void, Bill.total_amount), else_=0)), 0
                ).label("billed"),
                func.coalesce(
                    func.sum(case((Bill.status != BillStatus.void, Bill.amount_paid), else_=0)), 0
                ).label("collected"),
            )
            .select_from(ElectricityConnection)
            .outerjoin(Bill, Bill.connection_id == ElectricityConnection.id)
            .where(*conn_filters)
            .group_by(ElectricityConnection.connection_type)
        ).all()
    }

    by_connection_type: list[ConnectionTypeMetric] = []
    for ctype in (ConnectionType.residential, ConnectionType.commercial, ConnectionType.industrial):
        b_row = bill_stats_by_type.get(ctype)
        by_connection_type.append(
            ConnectionTypeMetric(
                connection_type=ctype,
                connections_count=conn_counts_by_type.get(ctype, 0),
                consumption_kwh=_d(b_row.kwh if b_row else 0),
                billed_amount=_d(b_row.billed if b_row else 0),
                collected_amount=_d(b_row.collected if b_row else 0),
            )
        )

    period_rows = db.execute(
        select(
            Bill.billing_period,
            func.coalesce(func.sum(Bill.consumption_kwh), 0).label("kwh"),
            func.coalesce(func.sum(Bill.total_amount), 0).label("billed"),
            func.coalesce(func.sum(Bill.amount_paid), 0).label("collected"),
            func.count(Bill.id).label("bills_count"),
        )
        .select_from(Bill)
        .join(ElectricityConnection, Bill.connection_id == ElectricityConnection.id)
        .where(Bill.status != BillStatus.void, *conn_filters)
        .group_by(Bill.billing_period)
        .order_by(Bill.billing_period.desc())
        .limit(6)
    ).all()

    recent_billing_periods = [
        {
            "billing_period": row.billing_period,
            "consumption_kwh": float(_d(row.kwh)),
            "billed_amount": float(_d(row.billed)),
            "collected_amount": float(_d(row.collected)),
            "bills_count": int(row.bills_count),
        }
        for row in reversed(period_rows)
    ]

    return DashboardSummaryOut(
        total_customers=int(cust_row.total),
        active_customers=int(cust_row.active),
        total_connections=int(conn_row.total),
        active_connections=int(conn_row.active),
        disconnected_connections=int(conn_row.disconnected),
        total_meters=int(meter_row.total),
        active_meters=int(meter_row.active),
        faulty_meters=int(meter_row.faulty),
        unbilled_readings_count=unbilled_readings_count,
        total_consumption_kwh=total_consumption_kwh,
        total_billed_amount=total_billed,
        total_collected_amount=total_collected,
        total_outstanding_balance=total_outstanding,
        overdue_bills_count=int(bill_row.overdue_count),
        overdue_amount=overdue_amount,
        collection_rate_percent=collection_rate,
        open_anomaly_alerts=open_anomaly_alerts,
        pending_work_orders=pending_work_orders,
        feeder_zones=feeder_zones,
        by_connection_type=by_connection_type,
        recent_billing_periods=recent_billing_periods,
    )
