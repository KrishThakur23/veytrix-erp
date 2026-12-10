from __future__ import annotations

import hashlib
import json
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, ROUND_HALF_UP

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload, selectinload

from app.models import (
    Bill,
    BillAdjustment,
    BillAdjustmentType,
    BillLineItem,
    BillLineType,
    BillStatus,
    Customer,
    ElectricityConnection,
    IdempotencyRecord,
    Meter,
    MeterReading,
    MeterStatus,
    Payment,
    PaymentAllocation,
    PaymentMethod,
    PaymentStatus,
    ReadingSource,
    ReconciliationBatch,
    TariffBillingModel,
    TariffPlan,
    TariffSlab,
    User,
)
from app.schemas import TariffSlabInput
from app.services.audit import record_audit
from app.services.codes import format_code, next_code_sequence

TWO_DP = Decimal("0.01")


def money(value: Decimal | int | float | str) -> Decimal:
    return Decimal(str(value)).quantize(TWO_DP, rounding=ROUND_HALF_UP)


def validate_tariff_slabs(slabs: list[TariffSlabInput]) -> list[TariffSlabInput]:
    ordered = sorted(slabs, key=lambda s: s.tier_order)
    if not ordered:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="At least one tariff slab is required.",
        )
    if ordered[0].min_kwh != Decimal("0"):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="First tariff slab must start at 0 kWh.",
        )
    for idx, slab in enumerate(ordered):
        is_last = idx == len(ordered) - 1
        if not is_last and slab.max_kwh is None:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail="Only the final tariff slab may have an unlimited (null) upper bound.",
            )
        if slab.max_kwh is not None and slab.max_kwh <= slab.min_kwh:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail=f"Slab {slab.tier_order} max_kwh must be greater than min_kwh.",
            )
        if idx > 0:
            prev = ordered[idx - 1]
            if prev.max_kwh != slab.min_kwh:
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                    detail=(
                        f"Tariff slabs must be contiguous: slab {slab.tier_order} min_kwh "
                        f"({slab.min_kwh}) must equal previous max_kwh ({prev.max_kwh})."
                    ),
                )
    return ordered


def compute_slab_breakdown(
    consumption_kwh: Decimal,
    slabs: list[TariffSlab],
    seasonal_multiplier: Decimal = Decimal("1.000"),
) -> tuple[Decimal, list[dict[str, object]]]:
    ordered = sorted(slabs, key=lambda s: s.tier_order)
    energy_total = Decimal("0.00")
    breakdown: list[dict[str, object]] = []

    for slab in ordered:
        if consumption_kwh <= slab.min_kwh:
            units = Decimal("0.00")
        elif slab.max_kwh is None:
            units = consumption_kwh - slab.min_kwh
        else:
            units = min(consumption_kwh, slab.max_kwh) - slab.min_kwh

        units = units.quantize(TWO_DP, rounding=ROUND_HALF_UP)
        if units > Decimal("0.00"):
            eff_rate = (slab.rate_per_kwh * seasonal_multiplier).quantize(
                Decimal("0.0001"), rounding=ROUND_HALF_UP
            )
            amount = (units * eff_rate).quantize(TWO_DP, rounding=ROUND_HALF_UP)
            max_label = "∞" if slab.max_kwh is None else f"{slab.max_kwh:g}"
            season_note = f" [×{seasonal_multiplier} seasonal]" if seasonal_multiplier != Decimal("1.000") else ""
            breakdown.append(
                {
                    "line_type": BillLineType.energy_slab,
                    "description": (
                        f"Energy Tier {slab.tier_order} ({slab.min_kwh:g}–{max_label} kWh @ "
                        f"${eff_rate:.4f}/kWh){season_note}"
                    ),
                    "quantity": units,
                    "unit_rate": eff_rate,
                    "amount": amount,
                }
            )
            energy_total += amount

    return energy_total.quantize(TWO_DP, rounding=ROUND_HALF_UP), breakdown


def _compute_energy_and_demand(
    reading: MeterReading,
    connection: ElectricityConnection,
    tariff: TariffPlan,
) -> tuple[Decimal, Decimal, Decimal, list[dict[str, object]]]:
    lines: list[dict[str, object]] = []
    seasonal_mult = Decimal(str(tariff.seasonal_multiplier or "1.000"))

    if (
        tariff.billing_model == TariffBillingModel.time_of_use
        and tariff.peak_rate_per_kwh is not None
        and tariff.off_peak_rate_per_kwh is not None
    ):
        if reading.peak_kwh is not None and reading.off_peak_kwh is not None:
            peak_kwh = money(reading.peak_kwh)
            off_peak_kwh = money(reading.off_peak_kwh)
        else:
            peak_kwh = (reading.consumption_kwh * Decimal("0.40")).quantize(TWO_DP, rounding=ROUND_HALF_UP)
            off_peak_kwh = (reading.consumption_kwh - peak_kwh).quantize(TWO_DP)

        peak_rate = (tariff.peak_rate_per_kwh * seasonal_mult).quantize(Decimal("0.0001"))
        off_rate = (tariff.off_peak_rate_per_kwh * seasonal_mult).quantize(Decimal("0.0001"))
        peak_amt = (peak_kwh * peak_rate).quantize(TWO_DP, rounding=ROUND_HALF_UP)
        off_amt = (off_peak_kwh * off_rate).quantize(TWO_DP, rounding=ROUND_HALF_UP)
        if peak_amt > Decimal("0.00"):
            lines.append(
                {
                    "line_type": BillLineType.tou_peak,
                    "description": f"Time-of-Use Peak Energy ({peak_kwh} kWh @ ${peak_rate:.4f}/kWh)",
                    "quantity": peak_kwh,
                    "unit_rate": peak_rate,
                    "amount": peak_amt,
                }
            )
        if off_amt > Decimal("0.00"):
            lines.append(
                {
                    "line_type": BillLineType.tou_off_peak,
                    "description": f"Time-of-Use Off-Peak Energy ({off_peak_kwh} kWh @ ${off_rate:.4f}/kWh)",
                    "quantity": off_peak_kwh,
                    "unit_rate": off_rate,
                    "amount": off_amt,
                }
            )
        energy_charge = (peak_amt + off_amt).quantize(TWO_DP)
    else:
        energy_charge, slab_lines = compute_slab_breakdown(
            reading.consumption_kwh, tariff.slabs, seasonal_multiplier=seasonal_mult
        )
        lines.extend(slab_lines)

    demand_charge = Decimal("0.00")
    demand_rate = money(tariff.demand_charge_per_kw)
    if demand_rate > Decimal("0.00"):
        billed_kw = (
            money(reading.peak_demand_kw)
            if reading.peak_demand_kw is not None and reading.peak_demand_kw > 0
            else (money(connection.sanctioned_load_kw) * Decimal("0.70")).quantize(TWO_DP)
        )
        demand_charge = (billed_kw * demand_rate).quantize(TWO_DP, rounding=ROUND_HALF_UP)
        if demand_charge > Decimal("0.00"):
            lines.append(
                {
                    "line_type": BillLineType.demand_charge,
                    "description": f"Peak Demand Charge ({billed_kw} kW @ ${demand_rate:.2f}/kW)",
                    "quantity": billed_kw,
                    "unit_rate": demand_rate,
                    "amount": demand_charge,
                }
            )

    subsidy_discount = Decimal("0.00")
    subsidy_pct = money(tariff.subsidy_percent)
    if subsidy_pct > Decimal("0.00") and energy_charge > Decimal("0.00"):
        eligible_ratio = Decimal("1.0000")
        if tariff.subsidy_max_kwh is not None and reading.consumption_kwh > tariff.subsidy_max_kwh:
            eligible_ratio = (tariff.subsidy_max_kwh / reading.consumption_kwh).quantize(
                Decimal("0.0001"), rounding=ROUND_HALF_UP
            )
        subsidy_discount = (
            energy_charge * eligible_ratio * (subsidy_pct / Decimal("100"))
        ).quantize(TWO_DP, rounding=ROUND_HALF_UP)
        if subsidy_discount > Decimal("0.00"):
            lines.append(
                {
                    "line_type": BillLineType.subsidy_discount,
                    "description": f"Lifeline / Government Subsidy Discount ({subsidy_pct:.1f}%)",
                    "quantity": Decimal("1.00"),
                    "unit_rate": -subsidy_discount,
                    "amount": -subsidy_discount,
                }
            )

    return energy_charge, demand_charge, subsidy_discount, lines


def _build_bill_for_reading(
    reading: MeterReading,
    connection: ElectricityConnection,
    *,
    invoice_number: str,
    issue_date: date | None = None,
    due_days: int = 15,
    extra_charge_amount: Decimal = Decimal("0.00"),
    extra_charge_description: str | None = None,
    notes: str | None = None,
) -> Bill:
    tariff = connection.tariff_plan
    customer = connection.customer
    eff_issue_date = issue_date or date.today()
    eff_due_date = eff_issue_date + timedelta(days=due_days)

    energy_charge, demand_charge, subsidy_discount, energy_lines = _compute_energy_and_demand(
        reading, connection, tariff
    )
    fixed_charge = money(tariff.fixed_monthly_charge)
    fuel_charge = (reading.consumption_kwh * tariff.fuel_adjustment_per_kwh).quantize(
        TWO_DP, rounding=ROUND_HALF_UP
    )

    reconnection_fee = money(connection.pending_reconnection_fee)
    extra_charge = money(extra_charge_amount)
    additional_charges = (reconnection_fee + extra_charge).quantize(TWO_DP, rounding=ROUND_HALF_UP)

    subtotal = max(
        Decimal("0.00"),
        (
            energy_charge
            + fixed_charge
            + demand_charge
            + fuel_charge
            + additional_charges
            - subsidy_discount
        ).quantize(TWO_DP, rounding=ROUND_HALF_UP),
    )
    tax_rate = money(tariff.tax_rate_percent)
    tax_amount = (subtotal * tax_rate / Decimal("100")).quantize(TWO_DP, rounding=ROUND_HALF_UP)
    total_amount = (subtotal + tax_amount).quantize(TWO_DP, rounding=ROUND_HALF_UP)

    available_credit = money(customer.credit_balance)
    credit_applied = min(available_credit, total_amount) if available_credit > 0 else Decimal("0.00")
    customer.credit_balance = (available_credit - credit_applied).quantize(TWO_DP)

    amount_paid = credit_applied
    balance_due = (total_amount - amount_paid).quantize(TWO_DP)

    now = datetime.now(timezone.utc)
    if balance_due == Decimal("0.00"):
        bill_status = BillStatus.paid
        paid_at: datetime | None = now
    elif amount_paid > Decimal("0.00"):
        bill_status = BillStatus.partially_paid
        paid_at = None
    elif eff_due_date < date.today():
        bill_status = BillStatus.overdue
        paid_at = None
    else:
        bill_status = BillStatus.unpaid
        paid_at = None

    bill = Bill(
        invoice_number=invoice_number,
        customer_id=customer.id,
        connection_id=connection.id,
        meter_reading_id=reading.id,
        tariff_plan_id=tariff.id,
        billing_period=reading.billing_period,
        previous_reading_kwh=reading.previous_reading_kwh,
        current_reading_kwh=reading.current_reading_kwh,
        consumption_kwh=reading.consumption_kwh,
        energy_charge=energy_charge,
        fixed_charge=fixed_charge,
        demand_charge=demand_charge,
        fuel_adjustment_charge=fuel_charge,
        additional_charges=additional_charges,
        subsidy_discount=subsidy_discount,
        adjustment_amount=Decimal("0.00"),
        subtotal=subtotal,
        tax_rate_percent=tax_rate,
        tax_amount=tax_amount,
        total_amount=total_amount,
        credit_applied=credit_applied,
        amount_paid=amount_paid,
        balance_due=balance_due,
        is_estimated=reading.is_estimated,
        status=bill_status,
        issue_date=eff_issue_date,
        due_date=eff_due_date,
        paid_at=paid_at,
        notes=notes,
    )

    for line in energy_lines:
        bill.line_items.append(
            BillLineItem(
                line_type=line["line_type"],  # type: ignore[arg-type]
                description=str(line["description"]),
                quantity=line["quantity"],  # type: ignore[arg-type]
                unit_rate=line["unit_rate"],  # type: ignore[arg-type]
                amount=line["amount"],  # type: ignore[arg-type]
            )
        )

    if fixed_charge > Decimal("0.00"):
        bill.line_items.append(
            BillLineItem(
                line_type=BillLineType.fixed_charge,
                description=f"Monthly Fixed Service Charge ({tariff.code} v{tariff.version})",
                quantity=Decimal("1.00"),
                unit_rate=fixed_charge,
                amount=fixed_charge,
            )
        )

    if fuel_charge > Decimal("0.00"):
        bill.line_items.append(
            BillLineItem(
                line_type=BillLineType.fuel_adjustment,
                description=f"Fuel & Grid Adjustment (${tariff.fuel_adjustment_per_kwh:.4f}/kWh)",
                quantity=reading.consumption_kwh,
                unit_rate=tariff.fuel_adjustment_per_kwh,
                amount=fuel_charge,
            )
        )

    if reconnection_fee > Decimal("0.00"):
        bill.line_items.append(
            BillLineItem(
                line_type=BillLineType.reconnection_fee,
                description="Service Reconnection Fee",
                quantity=Decimal("1.00"),
                unit_rate=reconnection_fee,
                amount=reconnection_fee,
            )
        )
        connection.pending_reconnection_fee = Decimal("0.00")

    if extra_charge > Decimal("0.00"):
        bill.line_items.append(
            BillLineItem(
                line_type=BillLineType.other_charge,
                description=extra_charge_description or "Additional Service Charge",
                quantity=Decimal("1.00"),
                unit_rate=extra_charge,
                amount=extra_charge,
            )
        )

    if tax_amount > Decimal("0.00"):
        bill.line_items.append(
            BillLineItem(
                line_type=BillLineType.tax,
                description=f"Electricity Duty & Utility Tax ({tax_rate:.2f}%)",
                quantity=subtotal,
                unit_rate=(tax_rate / Decimal("100")).quantize(Decimal("0.0001")),
                amount=tax_amount,
            )
        )

    reading.is_billed = True
    return bill


def generate_bill_for_reading(
    db: Session,
    reading: MeterReading,
    *,
    issue_date: date | None = None,
    due_days: int = 15,
    extra_charge_amount: Decimal = Decimal("0.00"),
    extra_charge_description: str | None = None,
    notes: str | None = None,
    invoice_number_override: str | None = None,
    actor: User | None = None,
) -> Bill:
    if reading.is_billed:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Meter reading #{reading.id} for {reading.billing_period} has already been billed.",
        )

    connection = db.execute(
        select(ElectricityConnection)
        .options(
            joinedload(ElectricityConnection.customer),
            joinedload(ElectricityConnection.tariff_plan).selectinload(TariffPlan.slabs),
        )
        .where(ElectricityConnection.id == reading.connection_id)
    ).scalar_one_or_none()
    if not connection:
        raise HTTPException(status_code=404, detail="Connection not found for meter reading.")

    existing_active_bill = db.execute(
        select(Bill).where(
            Bill.connection_id == connection.id,
            Bill.billing_period == reading.billing_period,
            Bill.status != BillStatus.void,
        )
    ).scalar_one_or_none()
    if existing_active_bill:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(
                f"Active bill {existing_active_bill.invoice_number} already exists for "
                f"connection {connection.account_number} in {reading.billing_period}."
            ),
        )

    period_compact = reading.billing_period.replace("-", "")
    prefix = f"INV-{period_compact}"
    invoice_number = invoice_number_override or format_code(
        prefix, next_code_sequence(db, Bill.invoice_number, prefix=prefix)
    )

    bill = _build_bill_for_reading(
        reading,
        connection,
        invoice_number=invoice_number,
        issue_date=issue_date,
        due_days=due_days,
        extra_charge_amount=extra_charge_amount,
        extra_charge_description=extra_charge_description,
        notes=notes,
    )
    db.add(bill)
    db.flush()

    if actor is not None:
        record_audit(
            db,
            actor=actor,
            action="bill.generated",
            entity_type="bill",
            entity_id=bill.id,
            entity_ref=bill.invoice_number,
            customer_id=bill.customer_id,
            summary=f"Generated invoice {bill.invoice_number} ({bill.billing_period}) for ${bill.total_amount}",
            after_state={
                "invoice_number": bill.invoice_number,
                "consumption_kwh": bill.consumption_kwh,
                "total_amount": bill.total_amount,
                "is_estimated": bill.is_estimated,
            },
        )
    return bill


def generate_billing_cycle(
    db: Session,
    billing_period: str,
    *,
    issue_date: date | None = None,
    due_days: int = 15,
    reading_ids: list[int] | None = None,
) -> tuple[list[Bill], int, list[str], list[int]]:
    filters = [
        MeterReading.billing_period == billing_period,
        MeterReading.is_billed.is_(False),
    ]
    if reading_ids is not None:
        filters.append(MeterReading.id.in_(reading_ids))

    unbilled_readings = list(
        db.execute(
            select(MeterReading)
            .options(
                joinedload(MeterReading.connection).joinedload(ElectricityConnection.customer),
                joinedload(MeterReading.connection)
                .joinedload(ElectricityConnection.tariff_plan)
                .selectinload(TariffPlan.slabs),
            )
            .where(*filters)
            .order_by(MeterReading.id.asc())
        ).scalars()
    )
    if not unbilled_readings:
        return [], 0, [], []

    billed_conn_ids = set(
        db.execute(
            select(Bill.connection_id).where(
                Bill.billing_period == billing_period,
                Bill.status != BillStatus.void,
            )
        ).scalars()
    )

    period_compact = billing_period.replace("-", "")
    prefix = f"INV-{period_compact}"
    seq = next_code_sequence(db, Bill.invoice_number, prefix=prefix)

    generated: list[Bill] = []
    skipped = 0
    errors: list[str] = []
    failed_ids: list[int] = []

    for reading in unbilled_readings:
        conn = reading.connection
        if not conn:
            skipped += 1
            failed_ids.append(reading.id)
            errors.append(f"Reading #{reading.id}: Connection not found.")
            continue
        if conn.id in billed_conn_ids:
            skipped += 1
            errors.append(
                f"Reading #{reading.id}: Active bill already exists for connection "
                f"{conn.account_number} in {billing_period}."
            )
            continue

        bill = _build_bill_for_reading(
            reading,
            conn,
            invoice_number=format_code(prefix, seq),
            issue_date=issue_date,
            due_days=due_days,
        )
        generated.append(bill)
        billed_conn_ids.add(conn.id)
        seq += 1

    if generated:
        db.add_all(generated)
        db.flush()

    return generated, skipped, errors, failed_ids


def generate_estimated_bills(
    db: Session,
    billing_period: str,
    *,
    connection_id: int | None = None,
    issue_date: date | None = None,
    due_days: int = 15,
    actor: User | None = None,
) -> list[Bill]:
    """Generate estimated bills for active connections missing readings in billing_period."""
    billed_conn_ids = set(
        db.execute(
            select(Bill.connection_id).where(
                Bill.billing_period == billing_period,
                Bill.status != BillStatus.void,
            )
        ).scalars()
    )
    reading_conn_ids = set(
        db.execute(
            select(MeterReading.connection_id).where(MeterReading.billing_period == billing_period)
        ).scalars()
    )

    conn_filters = []
    if connection_id is not None:
        conn_filters.append(ElectricityConnection.id == connection_id)

    conns = list(
        db.execute(
            select(ElectricityConnection)
            .options(
                joinedload(ElectricityConnection.customer),
                joinedload(ElectricityConnection.tariff_plan).selectinload(TariffPlan.slabs),
                selectinload(ElectricityConnection.meters),
            )
            .where(*conn_filters)
        ).scalars()
    )

    period_compact = billing_period.replace("-", "")
    prefix = f"INV-{period_compact}"
    seq = next_code_sequence(db, Bill.invoice_number, prefix=prefix)
    eff_date = issue_date or date.today()
    generated: list[Bill] = []

    for conn in conns:
        if conn.status.value != "active":
            continue
        if conn.id in billed_conn_ids or conn.id in reading_conn_ids:
            continue
        active_meter = next((m for m in conn.meters if m.status == MeterStatus.active), None)
        if not active_meter:
            continue

        prev_readings = list(
            db.execute(
                select(MeterReading.consumption_kwh)
                .where(MeterReading.connection_id == conn.id)
                .order_by(MeterReading.billing_period.desc())
                .limit(3)
            ).scalars()
        )
        if prev_readings:
            est_kwh = (sum(money(v) for v in prev_readings) / Decimal(len(prev_readings))).quantize(
                TWO_DP, rounding=ROUND_HALF_UP
            )
        else:
            est_kwh = (money(conn.sanctioned_load_kw) * Decimal("35")).quantize(TWO_DP)

        delta_reg = (est_kwh / active_meter.multiplier).quantize(TWO_DP, rounding=ROUND_HALF_UP)
        prev_reg = money(active_meter.last_reading_kwh)
        curr_reg = (prev_reg + delta_reg).quantize(TWO_DP)

        est_reading = MeterReading(
            meter_id=active_meter.id,
            connection_id=conn.id,
            billing_period=billing_period,
            reading_date=eff_date,
            previous_reading_kwh=prev_reg,
            current_reading_kwh=curr_reg,
            multiplier=active_meter.multiplier,
            consumption_kwh=est_kwh,
            is_estimated=True,
            reading_source=ReadingSource.estimated,
            recorded_by=actor.full_name if actor else "Billing Estimator",
            notes="Auto-estimated from historical baseline due to missing reading.",
            is_billed=False,
        )
        active_meter.last_reading_kwh = curr_reg
        db.add(est_reading)
        db.flush()

        bill = _build_bill_for_reading(
            est_reading,
            conn,
            invoice_number=format_code(prefix, seq),
            issue_date=eff_date,
            due_days=due_days,
            notes="Estimated bill — will true-up on next actual meter read.",
        )
        db.add(bill)
        generated.append(bill)
        seq += 1

    db.flush()
    if actor is not None and generated:
        record_audit(
            db,
            actor=actor,
            action="bill.estimated_batch",
            entity_type="bill",
            summary=f"Generated {len(generated)} estimated bills for {billing_period}",
            after_state={"billing_period": billing_period, "count": len(generated)},
        )
    return generated


def apply_bill_adjustment(
    db: Session,
    bill: Bill,
    *,
    adjustment_type: BillAdjustmentType,
    amount: Decimal,
    reason: str,
    actor: User | None = None,
) -> Bill:
    if bill.status == BillStatus.void:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail="Cannot adjust a void invoice."
        )
    adj_amt = money(amount)
    signed_delta = (
        -adj_amt
        if adjustment_type in (BillAdjustmentType.credit_note, BillAdjustmentType.subsidy_correction)
        else adj_amt
    )
    before = {
        "total_amount": bill.total_amount,
        "balance_due": bill.balance_due,
        "status": bill.status.value,
    }

    new_subtotal = max(Decimal("0.00"), (money(bill.subtotal) + signed_delta).quantize(TWO_DP))
    new_tax = (new_subtotal * money(bill.tax_rate_percent) / Decimal("100")).quantize(
        TWO_DP, rounding=ROUND_HALF_UP
    )
    new_total = (new_subtotal + new_tax).quantize(TWO_DP)

    bill.adjustment_amount = (money(bill.adjustment_amount) + signed_delta).quantize(TWO_DP)
    bill.subtotal = new_subtotal
    bill.tax_amount = new_tax
    bill.total_amount = new_total

    bill.line_items.append(
        BillLineItem(
            line_type=BillLineType.adjustment,
            description=f"{adjustment_type.value.replace('_', ' ').title()}: {reason}",
            quantity=Decimal("1.00"),
            unit_rate=signed_delta,
            amount=signed_delta,
        )
    )
    bill.adjustments.append(
        BillAdjustment(
            adjustment_type=adjustment_type,
            amount=adj_amt,
            reason=reason.strip(),
            created_by_user_id=actor.id if actor else None,
        )
    )

    paid = money(bill.amount_paid)
    if paid > new_total:
        refund_to_credit = (paid - new_total).quantize(TWO_DP)
        bill.amount_paid = new_total
        bill.balance_due = Decimal("0.00")
        bill.status = BillStatus.paid
        customer = db.get(Customer, bill.customer_id)
        if customer:
            customer.credit_balance = (money(customer.credit_balance) + refund_to_credit).quantize(
                TWO_DP
            )
    else:
        bill.balance_due = (new_total - paid).quantize(TWO_DP)
        if bill.balance_due == Decimal("0.00"):
            bill.status = BillStatus.paid
            bill.paid_at = bill.paid_at or datetime.now(timezone.utc)
        elif paid > Decimal("0.00"):
            bill.status = BillStatus.partially_paid
            bill.paid_at = None
        elif bill.due_date < date.today():
            bill.status = BillStatus.overdue
            bill.paid_at = None
        else:
            bill.status = BillStatus.unpaid
            bill.paid_at = None

    db.flush()
    record_audit(
        db,
        actor=actor,
        action="bill.adjusted",
        entity_type="bill",
        entity_id=bill.id,
        entity_ref=bill.invoice_number,
        customer_id=bill.customer_id,
        summary=f"Applied {adjustment_type.value} (${adj_amt}) to {bill.invoice_number}: {reason}",
        before_state=before,
        after_state={
            "total_amount": bill.total_amount,
            "balance_due": bill.balance_due,
            "status": bill.status.value,
        },
    )
    return bill


def _hash_payment_request(
    customer_id: int,
    amount: Decimal,
    bill_id: int | None,
    payment_method: PaymentMethod,
    reference_number: str | None,
) -> str:
    canonical = json.dumps(
        {
            "customer_id": customer_id,
            "amount": f"{money(amount):.2f}",
            "bill_id": bill_id,
            "payment_method": payment_method.value,
            "reference_number": reference_number or "",
        },
        sort_keys=True,
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def record_customer_payment(
    db: Session,
    *,
    customer_id: int,
    amount: Decimal,
    payment_method: PaymentMethod,
    bill_id: int | None = None,
    allocate_excess_to_account: bool = True,
    idempotency_key: str | None = None,
    reference_number: str | None = None,
    recorded_by: str = "Billing Desk",
    notes: str | None = None,
    paid_at: datetime | None = None,
    receipt_number_override: str | None = None,
    actor: User | None = None,
) -> tuple[Payment, bool]:
    """Record a payment with optional idempotency protection. Returns (payment, was_replayed)."""
    req_hash = _hash_payment_request(customer_id, amount, bill_id, payment_method, reference_number)
    clean_key = idempotency_key.strip() if idempotency_key and idempotency_key.strip() else None

    if clean_key is not None:
        existing_idem = db.execute(
            select(IdempotencyRecord).where(
                IdempotencyRecord.key == clean_key,
                IdempotencyRecord.endpoint == "/api/v1/payments",
            )
        ).scalar_one_or_none()
        if existing_idem is not None:
            if existing_idem.request_hash != req_hash:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail="Idempotency-Key was already used with different payment parameters.",
                )
            existing_payment_id = int(existing_idem.response_body["payment_id"])
            existing_payment = db.get(Payment, existing_payment_id)
            if existing_payment is not None:
                return existing_payment, True

    customer = db.get(Customer, customer_id)
    if not customer:
        raise HTTPException(status_code=404, detail="Customer not found.")

    remaining = money(amount)
    if remaining <= Decimal("0.00"):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Payment amount must be greater than zero.",
        )

    eff_paid_at = paid_at or datetime.now(timezone.utc)
    period_compact = eff_paid_at.strftime("%Y%m")
    prefix = f"RCP-{period_compact}"
    receipt_number = receipt_number_override or format_code(
        prefix, next_code_sequence(db, Payment.receipt_number, prefix=prefix)
    )

    candidate_bills: list[Bill] = []
    if bill_id is not None:
        target_bill = db.get(Bill, bill_id)
        if not target_bill or target_bill.customer_id != customer.id:
            raise HTTPException(status_code=404, detail="Target invoice not found for this customer.")
        if target_bill.status == BillStatus.void:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Cannot record payment against a void invoice.",
            )
        if target_bill.balance_due <= Decimal("0.00"):
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"Invoice {target_bill.invoice_number} is already fully paid.",
            )
        if not allocate_excess_to_account and remaining > target_bill.balance_due:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail=(
                    f"Payment (${remaining:.2f}) exceeds invoice balance due "
                    f"(${target_bill.balance_due:.2f})."
                ),
            )
        candidate_bills.append(target_bill)
        if allocate_excess_to_account:
            other_bills = list(
                db.execute(
                    select(Bill)
                    .where(
                        Bill.customer_id == customer.id,
                        Bill.id != target_bill.id,
                        Bill.status.in_([BillStatus.overdue, BillStatus.unpaid, BillStatus.partially_paid]),
                        Bill.balance_due > Decimal("0.00"),
                    )
                    .order_by(Bill.due_date.asc(), Bill.id.asc())
                ).scalars()
            )
            candidate_bills.extend(other_bills)
    else:
        candidate_bills = list(
            db.execute(
                select(Bill)
                .where(
                    Bill.customer_id == customer.id,
                    Bill.status.in_([BillStatus.overdue, BillStatus.unpaid, BillStatus.partially_paid]),
                    Bill.balance_due > Decimal("0.00"),
                )
                .order_by(Bill.due_date.asc(), Bill.id.asc())
            ).scalars()
        )

    payment = Payment(
        receipt_number=receipt_number,
        customer_id=customer.id,
        amount=money(amount),
        allocated_amount=Decimal("0.00"),
        unapplied_credit=Decimal("0.00"),
        payment_method=payment_method,
        status=PaymentStatus.completed,
        idempotency_key=clean_key,
        reference_number=reference_number,
        recorded_by=recorded_by,
        notes=notes,
        paid_at=eff_paid_at,
    )
    db.add(payment)

    total_allocated = Decimal("0.00")
    for bill in candidate_bills:
        if remaining <= Decimal("0.00"):
            break
        alloc = min(remaining, money(bill.balance_due))
        if alloc <= Decimal("0.00"):
            continue
        bill.amount_paid = (money(bill.amount_paid) + alloc).quantize(TWO_DP)
        bill.balance_due = (money(bill.total_amount) - money(bill.amount_paid)).quantize(TWO_DP)
        if bill.balance_due <= Decimal("0.00"):
            bill.balance_due = Decimal("0.00")
            bill.status = BillStatus.paid
            bill.paid_at = eff_paid_at
        else:
            bill.status = BillStatus.partially_paid

        payment.allocations.append(PaymentAllocation(bill=bill, allocated_amount=alloc))
        total_allocated = (total_allocated + alloc).quantize(TWO_DP)
        remaining = (remaining - alloc).quantize(TWO_DP)

    payment.allocated_amount = total_allocated
    payment.unapplied_credit = remaining
    if remaining > Decimal("0.00"):
        customer.credit_balance = (money(customer.credit_balance) + remaining).quantize(TWO_DP)

    db.flush()

    if clean_key is not None:
        db.add(
            IdempotencyRecord(
                key=clean_key,
                endpoint="/api/v1/payments",
                actor_user_id=actor.id if actor else None,
                request_hash=req_hash,
                response_status=201,
                response_body={"payment_id": payment.id, "receipt_number": payment.receipt_number},
            )
        )

    if actor is not None:
        record_audit(
            db,
            actor=actor,
            action="payment.recorded",
            entity_type="payment",
            entity_id=payment.id,
            entity_ref=payment.receipt_number,
            customer_id=customer.id,
            summary=f"Recorded ${payment.amount} ({payment_method.value}) receipt {payment.receipt_number}",
            after_state={
                "receipt_number": payment.receipt_number,
                "amount": payment.amount,
                "allocated_amount": payment.allocated_amount,
                "unapplied_credit": payment.unapplied_credit,
            },
        )

    db.flush()
    return payment, False


def reverse_customer_payment(
    db: Session,
    payment: Payment,
    *,
    reason: str,
    refund: bool = False,
    actor: User | None = None,
) -> Payment:
    if payment.status != PaymentStatus.completed:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Payment {payment.receipt_number} is already {payment.status.value}.",
        )

    customer = db.get(Customer, payment.customer_id)
    if not customer:
        raise HTTPException(status_code=404, detail="Customer not found.")

    if payment.unapplied_credit > Decimal("0.00"):
        if money(customer.credit_balance) < money(payment.unapplied_credit):
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=(
                    f"Cannot reverse payment {payment.receipt_number}: ${payment.unapplied_credit} "
                    "of unapplied credit has already been consumed by a subsequent invoice."
                ),
            )
        customer.credit_balance = (
            money(customer.credit_balance) - money(payment.unapplied_credit)
        ).quantize(TWO_DP)

    for alloc in payment.allocations:
        bill = db.get(Bill, alloc.bill_id)
        if not bill:
            continue
        bill.amount_paid = max(
            Decimal("0.00"), (money(bill.amount_paid) - money(alloc.allocated_amount)).quantize(TWO_DP)
        )
        bill.balance_due = (money(bill.total_amount) - money(bill.amount_paid)).quantize(TWO_DP)
        if bill.balance_due <= Decimal("0.00"):
            bill.status = BillStatus.paid
        elif bill.amount_paid > Decimal("0.00"):
            bill.status = BillStatus.partially_paid
            bill.paid_at = None
        elif bill.due_date < date.today():
            bill.status = BillStatus.overdue
            bill.paid_at = None
        else:
            bill.status = BillStatus.unpaid
            bill.paid_at = None

    now = datetime.now(timezone.utc)
    before_status = payment.status.value
    payment.status = PaymentStatus.refunded if refund else PaymentStatus.reversed
    payment.reversed_at = now
    payment.reversed_by_user_id = actor.id if actor else None
    payment.reversal_reason = reason.strip()

    db.flush()
    record_audit(
        db,
        actor=actor,
        action="payment.refunded" if refund else "payment.reversed",
        entity_type="payment",
        entity_id=payment.id,
        entity_ref=payment.receipt_number,
        customer_id=customer.id,
        summary=f"{'Refunded' if refund else 'Reversed'} payment {payment.receipt_number} (${payment.amount}): {reason}",
        before_state={"status": before_status, "amount": payment.amount},
        after_state={"status": payment.status.value, "reversal_reason": payment.reversal_reason},
    )
    return payment


def mark_overdue_bills(db: Session, as_of_date: date | None = None) -> int:
    cutoff = as_of_date or date.today()
    overdue_candidates = list(
        db.execute(
            select(Bill).where(
                Bill.status.in_([BillStatus.unpaid, BillStatus.partially_paid]),
                Bill.due_date < cutoff,
                Bill.balance_due > Decimal("0.00"),
            )
        ).scalars()
    )
    for bill in overdue_candidates:
        bill.status = BillStatus.overdue
    db.flush()
    return len(overdue_candidates)
