from __future__ import annotations

from decimal import Decimal

from sqlalchemy import case, func, select
from sqlalchemy.orm import Session

from app.models import (
    AnomalyAlert,
    Bill,
    BillStatus,
    ConnectionStatus,
    ElectricityConnection,
    FieldWorkOrder,
    Meter,
    MeterReading,
    MeterStatus,
    Payment,
    PaymentStatus,
    SmartMeterTelemetry,
)
from app.schemas import (
    AnomalyAlertOut,
    BillAdjustmentOut,
    BillLineItemOut,
    BillOut,
    ConnectionOut,
    CustomerOut,
    MeterOut,
    MeterReadingOut,
    PaymentAllocationOut,
    PaymentOut,
    TelemetryOut,
    WorkOrderOut,
)


def enrich_customers(db: Session, customers: list[object]) -> list[CustomerOut]:
    if not customers:
        return []
    customer_ids = [c.id for c in customers]  # type: ignore[attr-defined]

    bill_stats_rows = db.execute(
        select(
            Bill.customer_id,
            func.coalesce(
                func.sum(case((Bill.status != BillStatus.void, Bill.total_amount), else_=0)), 0
            ).label("total_billed"),
            func.coalesce(
                func.sum(case((Bill.status != BillStatus.void, Bill.amount_paid), else_=0)), 0
            ).label("total_paid"),
            func.coalesce(
                func.sum(case((Bill.status != BillStatus.void, Bill.balance_due), else_=0)), 0
            ).label("outstanding_balance"),
        )
        .where(Bill.customer_id.in_(customer_ids))
        .group_by(Bill.customer_id)
    ).all()
    bill_map = {row.customer_id: row for row in bill_stats_rows}

    conn_stats_rows = db.execute(
        select(
            ElectricityConnection.customer_id,
            func.count(ElectricityConnection.id).label("total_conns"),
            func.coalesce(
                func.sum(case((ElectricityConnection.status == ConnectionStatus.active, 1), else_=0)),
                0,
            ).label("active_conns"),
        )
        .where(ElectricityConnection.customer_id.in_(customer_ids))
        .group_by(ElectricityConnection.customer_id)
    ).all()
    conn_map = {row.customer_id: row for row in conn_stats_rows}

    result: list[CustomerOut] = []
    for c in customers:
        b = bill_map.get(c.id)  # type: ignore[attr-defined]
        cn = conn_map.get(c.id)  # type: ignore[attr-defined]
        out = CustomerOut.model_validate(c)
        if b:
            out.total_billed = Decimal(str(b.total_billed)).quantize(Decimal("0.01"))
            out.total_paid = Decimal(str(b.total_paid)).quantize(Decimal("0.01"))
            out.outstanding_balance = Decimal(str(b.outstanding_balance)).quantize(Decimal("0.01"))
        if cn:
            out.connections_count = int(cn.total_conns)
            out.active_connections_count = int(cn.active_conns)
        result.append(out)
    return result


def serialize_connection(conn: ElectricityConnection) -> ConnectionOut:
    active_meter = next((m for m in conn.meters if m.status == MeterStatus.active), None)
    out = ConnectionOut.model_validate(conn)
    if conn.customer:
        out.customer_code = conn.customer.customer_code
        out.customer_name = conn.customer.full_name
    if conn.tariff_plan:
        out.tariff_code = conn.tariff_plan.code
        out.tariff_name = conn.tariff_plan.name
    if active_meter:
        out.active_meter_id = active_meter.id
        out.active_meter_serial = active_meter.meter_serial
        out.active_meter_last_reading = active_meter.last_reading_kwh
    return out


def serialize_meter(meter: Meter) -> MeterOut:
    out = MeterOut.model_validate(meter)
    if meter.connection:
        out.connection_account_number = meter.connection.account_number
        if meter.connection.customer:
            out.customer_name = meter.connection.customer.full_name
    return out


def serialize_reading(reading: MeterReading) -> MeterReadingOut:
    out = MeterReadingOut.model_validate(reading)
    if reading.meter:
        out.meter_serial = reading.meter.meter_serial
    if reading.connection:
        out.connection_account_number = reading.connection.account_number
        out.connection_type = reading.connection.connection_type
        out.customer_id = reading.connection.customer_id
        if reading.connection.customer:
            out.customer_name = reading.connection.customer.full_name
    return out


def serialize_bill(bill: Bill) -> BillOut:
    out = BillOut.model_validate(bill)
    if bill.customer:
        out.customer_code = bill.customer.customer_code
        out.customer_name = bill.customer.full_name
    if bill.connection:
        out.connection_account_number = bill.connection.account_number
        out.connection_type = bill.connection.connection_type
    if bill.meter_reading and bill.meter_reading.meter:
        out.meter_serial = bill.meter_reading.meter.meter_serial
    if bill.tariff_plan:
        out.tariff_name = f"{bill.tariff_plan.name} (v{bill.tariff_plan.version})"
    out.line_items = [BillLineItemOut.model_validate(li) for li in bill.line_items]
    out.adjustments = [BillAdjustmentOut.model_validate(ad) for ad in bill.adjustments]
    return out


def serialize_payment(payment: Payment) -> PaymentOut:
    out = PaymentOut.model_validate(payment)
    if payment.customer:
        out.customer_code = payment.customer.customer_code
        out.customer_name = payment.customer.full_name
    allocs: list[PaymentAllocationOut] = []
    for a in payment.allocations:
        item = PaymentAllocationOut.model_validate(a)
        if a.bill:
            item.invoice_number = a.bill.invoice_number
            item.billing_period = a.bill.billing_period
        allocs.append(item)
    out.allocations = allocs
    return out


def serialize_telemetry(row: SmartMeterTelemetry) -> TelemetryOut:
    out = TelemetryOut.model_validate(row)
    if row.meter:
        out.meter_serial = row.meter.meter_serial
    return out


def serialize_anomaly(alert: AnomalyAlert) -> AnomalyAlertOut:
    out = AnomalyAlertOut.model_validate(alert)
    if alert.connection:
        out.connection_account_number = alert.connection.account_number
        out.customer_id = alert.connection.customer_id
        out.feeder_zone = alert.connection.feeder_zone
        if alert.connection.customer:
            out.customer_name = alert.connection.customer.full_name
    if alert.meter:
        out.meter_serial = alert.meter.meter_serial
    return out


def serialize_work_order(wo: FieldWorkOrder) -> WorkOrderOut:
    out = WorkOrderOut.model_validate(wo)
    if wo.customer:
        out.customer_name = wo.customer.full_name
        out.customer_code = wo.customer.customer_code
    if wo.connection:
        out.connection_account_number = wo.connection.account_number
        out.service_address = wo.connection.service_address
    if wo.meter:
        out.meter_serial = wo.meter.meter_serial
    if wo.assigned_technician:
        out.assigned_technician_name = wo.assigned_technician.full_name
    return out
