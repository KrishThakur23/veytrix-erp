from __future__ import annotations

import math
from datetime import date
from decimal import Decimal

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session, joinedload, selectinload

from app.config import get_settings
from app.database import get_db
from app.models import (
    Bill,
    BillStatus,
    ConnectionType,
    Customer,
    ElectricityConnection,
    MeterReading,
    TariffPlan,
    TariffSlab,
    User,
    UserRole,
)
from app.schemas import (
    BillAdjustmentCreate,
    BillOut,
    GenerateBillRequest,
    GenerateBillingCycleRequest,
    GenerateBillingCycleResponse,
    GenerateEstimatedBillsRequest,
    InvoiceDocumentOut,
    PaginatedResponse,
    TariffPlanCreate,
    TariffPlanOut,
    TariffPlanUpdate,
)
from app.services.audit import record_audit
from app.services.auth import EMPLOYEE_READ_ROLES, ensure_customer_access, require_roles
from app.services.billing_engine import (
    apply_bill_adjustment,
    generate_bill_for_reading,
    generate_billing_cycle,
    generate_estimated_bills,
    mark_overdue_bills,
    money,
    validate_tariff_slabs,
)
from app.services.metrics import bills_generated_total
from app.services.queries import enrich_customers, serialize_bill, serialize_connection
from app.services.sap_isu.hooks import notify_entity_changed

router = APIRouter(prefix="/api/v1/billing", tags=["Billing & Tariffs"])


def _load_bill(db: Session, bill_id: int) -> Bill:
    bill = db.execute(
        select(Bill)
        .options(
            joinedload(Bill.customer),
            joinedload(Bill.connection).selectinload(ElectricityConnection.meters),
            joinedload(Bill.connection).joinedload(ElectricityConnection.tariff_plan),
            joinedload(Bill.meter_reading).joinedload(MeterReading.meter),
            joinedload(Bill.tariff_plan),
            selectinload(Bill.line_items),
            selectinload(Bill.adjustments),
        )
        .where(Bill.id == bill_id)
    ).scalar_one_or_none()
    if not bill:
        raise HTTPException(status_code=404, detail="Bill / invoice not found.")
    return bill


@router.get("/tariffs", response_model=list[TariffPlanOut])
def list_tariffs(
    connection_type: ConnectionType | None = Query(default=None),
    is_active: bool | None = Query(default=None),
    db: Session = Depends(get_db),
    _actor: User = Depends(require_roles(*EMPLOYEE_READ_ROLES, UserRole.customer)),
) -> list[TariffPlanOut]:
    filters = []
    if connection_type is not None:
        filters.append(TariffPlan.connection_type == connection_type)
    if is_active is not None:
        filters.append(TariffPlan.is_active == is_active)

    plans = list(
        db.execute(
            select(TariffPlan)
            .options(selectinload(TariffPlan.slabs))
            .where(*filters)
            .order_by(
                TariffPlan.connection_type.asc(),
                TariffPlan.is_default.desc(),
                TariffPlan.code.asc(),
                TariffPlan.version.desc(),
            )
        ).scalars()
    )
    return [TariffPlanOut.model_validate(p) for p in plans]


@router.post("/tariffs", response_model=TariffPlanOut, status_code=status.HTTP_201_CREATED)
def create_tariff(
    payload: TariffPlanCreate,
    db: Session = Depends(get_db),
    actor: User = Depends(require_roles(UserRole.admin, UserRole.billing_officer)),
) -> TariffPlanOut:
    code = payload.code.strip().upper()
    existing = db.execute(
        select(TariffPlan.id).where(TariffPlan.code == code, TariffPlan.version == 1)
    ).scalar_one_or_none()
    if existing is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail=f"Tariff code {code} already exists."
        )

    ordered_slabs = validate_tariff_slabs(payload.slabs)
    if payload.is_default:
        others = db.execute(
            select(TariffPlan).where(
                TariffPlan.connection_type == payload.connection_type,
                TariffPlan.is_default.is_(True),
            )
        ).scalars()
        for other in others:
            other.is_default = False

    plan = TariffPlan(
        code=code,
        version=1,
        name=payload.name.strip(),
        connection_type=payload.connection_type,
        billing_model=payload.billing_model,
        fixed_monthly_charge=payload.fixed_monthly_charge,
        fuel_adjustment_per_kwh=payload.fuel_adjustment_per_kwh,
        peak_rate_per_kwh=payload.peak_rate_per_kwh,
        off_peak_rate_per_kwh=payload.off_peak_rate_per_kwh,
        demand_charge_per_kw=payload.demand_charge_per_kw,
        seasonal_multiplier=payload.seasonal_multiplier,
        subsidy_percent=payload.subsidy_percent,
        subsidy_max_kwh=payload.subsidy_max_kwh,
        tax_rate_percent=payload.tax_rate_percent,
        late_fee_percent=payload.late_fee_percent,
        reconnection_fee=payload.reconnection_fee,
        effective_from=payload.effective_from or date.today(),
        effective_to=payload.effective_to,
        is_active=payload.is_active,
        is_default=payload.is_default,
        description=payload.description,
    )
    for slab in ordered_slabs:
        plan.slabs.append(
            TariffSlab(
                tier_order=slab.tier_order,
                min_kwh=slab.min_kwh,
                max_kwh=slab.max_kwh,
                rate_per_kwh=slab.rate_per_kwh,
            )
        )
    db.add(plan)
    db.flush()
    record_audit(
        db,
        actor=actor,
        action="tariff.created",
        entity_type="tariff_plan",
        entity_id=plan.id,
        entity_ref=f"{plan.code}:v{plan.version}",
        summary=f"Created tariff {plan.code} v{plan.version} ({plan.billing_model.value})",
        after_state={"code": plan.code, "version": plan.version, "billing_model": plan.billing_model.value},
    )
    db.commit()
    loaded = db.execute(
        select(TariffPlan).options(selectinload(TariffPlan.slabs)).where(TariffPlan.id == plan.id)
    ).scalar_one()
    return TariffPlanOut.model_validate(loaded)


@router.post("/tariffs/{tariff_id}/new-version", response_model=TariffPlanOut, status_code=status.HTTP_201_CREATED)
def create_tariff_version(
    tariff_id: int,
    payload: TariffPlanUpdate,
    db: Session = Depends(get_db),
    actor: User = Depends(require_roles(UserRole.admin, UserRole.billing_officer)),
) -> TariffPlanOut:
    prev = db.execute(
        select(TariffPlan).options(selectinload(TariffPlan.slabs)).where(TariffPlan.id == tariff_id)
    ).scalar_one_or_none()
    if not prev:
        raise HTTPException(status_code=404, detail="Base tariff plan not found.")

    max_ver = int(
        db.execute(select(func.max(TariffPlan.version)).where(TariffPlan.code == prev.code)).scalar_one()
        or prev.version
    )
    eff_from = date.today()
    prev.is_active = False
    prev.effective_to = eff_from
    was_default = prev.is_default
    if was_default:
        prev.is_default = False

    new_plan = TariffPlan(
        code=prev.code,
        version=max_ver + 1,
        parent_tariff_id=prev.id,
        name=payload.name.strip() if payload.name else prev.name,
        connection_type=prev.connection_type,
        billing_model=payload.billing_model or prev.billing_model,
        fixed_monthly_charge=(
            payload.fixed_monthly_charge
            if payload.fixed_monthly_charge is not None
            else prev.fixed_monthly_charge
        ),
        fuel_adjustment_per_kwh=(
            payload.fuel_adjustment_per_kwh
            if payload.fuel_adjustment_per_kwh is not None
            else prev.fuel_adjustment_per_kwh
        ),
        peak_rate_per_kwh=(
            payload.peak_rate_per_kwh
            if payload.peak_rate_per_kwh is not None
            else prev.peak_rate_per_kwh
        ),
        off_peak_rate_per_kwh=(
            payload.off_peak_rate_per_kwh
            if payload.off_peak_rate_per_kwh is not None
            else prev.off_peak_rate_per_kwh
        ),
        demand_charge_per_kw=(
            payload.demand_charge_per_kw
            if payload.demand_charge_per_kw is not None
            else prev.demand_charge_per_kw
        ),
        seasonal_multiplier=(
            payload.seasonal_multiplier
            if payload.seasonal_multiplier is not None
            else prev.seasonal_multiplier
        ),
        subsidy_percent=(
            payload.subsidy_percent if payload.subsidy_percent is not None else prev.subsidy_percent
        ),
        subsidy_max_kwh=(
            payload.subsidy_max_kwh if payload.subsidy_max_kwh is not None else prev.subsidy_max_kwh
        ),
        tax_rate_percent=(
            payload.tax_rate_percent if payload.tax_rate_percent is not None else prev.tax_rate_percent
        ),
        late_fee_percent=(
            payload.late_fee_percent if payload.late_fee_percent is not None else prev.late_fee_percent
        ),
        reconnection_fee=(
            payload.reconnection_fee if payload.reconnection_fee is not None else prev.reconnection_fee
        ),
        effective_from=eff_from,
        is_active=True,
        is_default=payload.is_default if payload.is_default is not None else was_default,
        description=payload.description if payload.description is not None else prev.description,
    )

    if payload.slabs is not None:
        ordered_slabs = validate_tariff_slabs(payload.slabs)
        for s in ordered_slabs:
            new_plan.slabs.append(
                TariffSlab(
                    tier_order=s.tier_order,
                    min_kwh=s.min_kwh,
                    max_kwh=s.max_kwh,
                    rate_per_kwh=s.rate_per_kwh,
                )
            )
    else:
        for s in prev.slabs:
            new_plan.slabs.append(
                TariffSlab(
                    tier_order=s.tier_order,
                    min_kwh=s.min_kwh,
                    max_kwh=s.max_kwh,
                    rate_per_kwh=s.rate_per_kwh,
                )
            )

    db.add(new_plan)
    db.flush()
    record_audit(
        db,
        actor=actor,
        action="tariff.new_version",
        entity_type="tariff_plan",
        entity_id=new_plan.id,
        entity_ref=f"{new_plan.code}:v{new_plan.version}",
        summary=f"Published tariff {new_plan.code} v{new_plan.version} (superseding v{prev.version})",
        before_state={"version": prev.version, "fixed_monthly_charge": prev.fixed_monthly_charge},
        after_state={"version": new_plan.version, "fixed_monthly_charge": new_plan.fixed_monthly_charge},
    )
    db.commit()
    loaded = db.execute(
        select(TariffPlan).options(selectinload(TariffPlan.slabs)).where(TariffPlan.id == new_plan.id)
    ).scalar_one()
    return TariffPlanOut.model_validate(loaded)


@router.patch("/tariffs/{tariff_id}", response_model=TariffPlanOut)
def update_tariff(
    tariff_id: int,
    payload: TariffPlanUpdate,
    db: Session = Depends(get_db),
    actor: User = Depends(require_roles(UserRole.admin, UserRole.billing_officer)),
) -> TariffPlanOut:
    plan = db.execute(
        select(TariffPlan).options(selectinload(TariffPlan.slabs)).where(TariffPlan.id == tariff_id)
    ).scalar_one_or_none()
    if not plan:
        raise HTTPException(status_code=404, detail="Tariff plan not found.")

    data = payload.model_dump(exclude_unset=True)
    before = {k: getattr(plan, k) for k in data if k != "slabs"}
    slabs_input = data.pop("slabs", None)
    if data.get("is_default") is True:
        others = db.execute(
            select(TariffPlan).where(
                TariffPlan.connection_type == plan.connection_type,
                TariffPlan.id != plan.id,
                TariffPlan.is_default.is_(True),
            )
        ).scalars()
        for other in others:
            other.is_default = False

    for field, value in data.items():
        setattr(plan, field, value)

    if slabs_input is not None:
        ordered_slabs = validate_tariff_slabs(payload.slabs or [])
        plan.slabs.clear()
        db.flush()
        for slab in ordered_slabs:
            plan.slabs.append(
                TariffSlab(
                    tier_order=slab.tier_order,
                    min_kwh=slab.min_kwh,
                    max_kwh=slab.max_kwh,
                    rate_per_kwh=slab.rate_per_kwh,
                )
            )

    record_audit(
        db,
        actor=actor,
        action="tariff.updated",
        entity_type="tariff_plan",
        entity_id=plan.id,
        entity_ref=f"{plan.code}:v{plan.version}",
        summary=f"Modified tariff {plan.code} v{plan.version}",
        before_state=before,
        after_state=data,
    )
    db.commit()
    loaded = db.execute(
        select(TariffPlan).options(selectinload(TariffPlan.slabs)).where(TariffPlan.id == plan.id)
    ).scalar_one()
    return TariffPlanOut.model_validate(loaded)


@router.get("/bills", response_model=PaginatedResponse[BillOut])
def list_bills(
    q: str | None = Query(default=None),
    bill_status: BillStatus | None = Query(default=None, alias="status"),
    billing_period: str | None = Query(default=None),
    customer_id: int | None = Query(default=None),
    connection_id: int | None = Query(default=None),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=200),
    db: Session = Depends(get_db),
    actor: User = Depends(require_roles(*EMPLOYEE_READ_ROLES, UserRole.customer)),
) -> PaginatedResponse[BillOut]:
    filters = []
    if bill_status is not None:
        filters.append(Bill.status == bill_status)
    if billing_period:
        filters.append(Bill.billing_period == billing_period)
    if connection_id is not None:
        filters.append(Bill.connection_id == connection_id)

    if actor.role == UserRole.customer:
        if customer_id is not None:
            ensure_customer_access(actor, customer_id)
        filters.append(Bill.customer_id == actor.customer_id)
    elif customer_id is not None:
        filters.append(Bill.customer_id == customer_id)

    stmt = (
        select(Bill)
        .join(Customer, Bill.customer_id == Customer.id)
        .join(ElectricityConnection, Bill.connection_id == ElectricityConnection.id)
    )
    count_stmt = (
        select(func.count(Bill.id))
        .join(Customer, Bill.customer_id == Customer.id)
        .join(ElectricityConnection, Bill.connection_id == ElectricityConnection.id)
    )

    if q and q.strip():
        pattern = f"%{q.strip()}%"
        filters.append(
            or_(
                Bill.invoice_number.ilike(pattern),
                Bill.billing_period.ilike(pattern),
                Customer.full_name.ilike(pattern),
                Customer.customer_code.ilike(pattern),
                ElectricityConnection.account_number.ilike(pattern),
            )
        )

    total = int(db.execute(count_stmt.where(*filters)).scalar_one())
    total_pages = max(1, math.ceil(total / page_size))

    rows = list(
        db.execute(
            stmt.options(
                joinedload(Bill.customer),
                joinedload(Bill.connection),
                joinedload(Bill.tariff_plan),
                joinedload(Bill.meter_reading).joinedload(MeterReading.meter),
                selectinload(Bill.line_items),
                selectinload(Bill.adjustments),
            )
            .where(*filters)
            .order_by(Bill.issue_date.desc(), Bill.id.desc())
            .offset((page - 1) * page_size)
            .limit(page_size)
        ).scalars()
    )

    return PaginatedResponse(
        items=[serialize_bill(b) for b in rows],
        total=total,
        page=page,
        page_size=page_size,
        total_pages=total_pages,
    )


@router.post("/generate", response_model=BillOut, status_code=status.HTTP_201_CREATED)
def generate_bill(
    payload: GenerateBillRequest,
    db: Session = Depends(get_db),
    actor: User = Depends(require_roles(UserRole.admin, UserRole.billing_officer)),
) -> BillOut:
    reading = db.get(MeterReading, payload.meter_reading_id)
    if not reading:
        raise HTTPException(status_code=404, detail="Meter reading not found.")

    bill = generate_bill_for_reading(
        db,
        reading,
        issue_date=payload.issue_date,
        due_days=payload.due_days,
        extra_charge_amount=payload.extra_charge_amount,
        extra_charge_description=payload.extra_charge_description,
        notes=payload.notes,
        actor=actor,
    )
    bills_generated_total.labels(mode="single").inc()
    db.commit()
    notify_entity_changed(db, "bill", bill.id, actor_email=actor.email)
    return serialize_bill(_load_bill(db, bill.id))


@router.post("/generate-cycle", response_model=GenerateBillingCycleResponse)
def run_billing_cycle(
    payload: GenerateBillingCycleRequest,
    db: Session = Depends(get_db),
    actor: User = Depends(require_roles(UserRole.admin, UserRole.billing_officer)),
) -> GenerateBillingCycleResponse:
    generated, skipped, errors, _ = generate_billing_cycle(
        db,
        payload.billing_period,
        issue_date=payload.issue_date,
        due_days=payload.due_days,
    )
    total_billed = sum((money(b.total_amount) for b in generated), Decimal("0.00"))
    if generated:
        bills_generated_total.labels(mode="cycle").inc(len(generated))
    record_audit(
        db,
        actor=actor,
        action="billing_cycle.executed",
        entity_type="bill",
        summary=f"Ran billing cycle for {payload.billing_period}: {len(generated)} invoices (${total_billed:.2f})",
        after_state={"billing_period": payload.billing_period, "generated": len(generated), "total": total_billed},
    )
    db.commit()
    notify_entity_changed(db, "bill", [b.id for b in generated], actor_email=actor.email)
    return GenerateBillingCycleResponse(
        billing_period=payload.billing_period,
        generated_count=len(generated),
        skipped_count=skipped,
        total_billed_amount=money(total_billed),
        generated_bill_ids=[b.id for b in generated],
        errors=errors,
    )


@router.post("/generate-estimated", response_model=list[BillOut], status_code=status.HTTP_201_CREATED)
def generate_estimated(
    payload: GenerateEstimatedBillsRequest,
    db: Session = Depends(get_db),
    actor: User = Depends(require_roles(UserRole.admin, UserRole.billing_officer)),
) -> list[BillOut]:
    generated = generate_estimated_bills(
        db,
        payload.billing_period,
        connection_id=payload.connection_id,
        issue_date=payload.issue_date,
        due_days=payload.due_days,
        actor=actor,
    )
    if generated:
        bills_generated_total.labels(mode="estimated").inc(len(generated))
    db.commit()
    return [serialize_bill(_load_bill(db, b.id)) for b in generated]


@router.post("/mark-overdue")
def run_overdue_assessment(
    db: Session = Depends(get_db),
    actor: User = Depends(require_roles(UserRole.admin, UserRole.billing_officer)),
) -> dict[str, int]:
    updated = mark_overdue_bills(db)
    record_audit(
        db,
        actor=actor,
        action="billing.overdue_sweep",
        entity_type="bill",
        summary=f"Assessed overdue invoices: {updated} marked overdue",
    )
    db.commit()
    return {"marked_overdue_count": updated}


@router.get("/bills/{bill_id}", response_model=BillOut)
def get_bill(
    bill_id: int,
    db: Session = Depends(get_db),
    actor: User = Depends(require_roles(*EMPLOYEE_READ_ROLES, UserRole.customer)),
) -> BillOut:
    bill = _load_bill(db, bill_id)
    if actor.role == UserRole.customer:
        ensure_customer_access(actor, bill.customer_id)
    return serialize_bill(bill)


@router.get("/bills/{bill_id}/invoice", response_model=InvoiceDocumentOut)
def get_invoice_document(
    bill_id: int,
    db: Session = Depends(get_db),
    actor: User = Depends(require_roles(*EMPLOYEE_READ_ROLES, UserRole.customer)),
) -> InvoiceDocumentOut:
    settings = get_settings()
    bill = _load_bill(db, bill_id)
    if actor.role == UserRole.customer:
        ensure_customer_access(actor, bill.customer_id)
    customer_out = enrich_customers(db, [bill.customer])[0]
    connection_out = serialize_connection(bill.connection)
    return InvoiceDocumentOut(
        utility_name=settings.utility_name,
        utility_tax_id=settings.utility_tax_id,
        utility_address=settings.utility_address,
        bill=serialize_bill(bill),
        customer=customer_out,
        connection=connection_out,
    )


@router.post("/bills/{bill_id}/adjust", response_model=BillOut)
def adjust_bill(
    bill_id: int,
    payload: BillAdjustmentCreate,
    db: Session = Depends(get_db),
    actor: User = Depends(require_roles(UserRole.admin, UserRole.billing_officer)),
) -> BillOut:
    bill = _load_bill(db, bill_id)
    apply_bill_adjustment(
        db,
        bill,
        adjustment_type=payload.adjustment_type,
        amount=payload.amount,
        reason=payload.reason,
        actor=actor,
    )
    db.commit()
    return serialize_bill(_load_bill(db, bill.id))


@router.post("/bills/{bill_id}/void", response_model=BillOut)
def void_bill(
    bill_id: int,
    db: Session = Depends(get_db),
    actor: User = Depends(require_roles(UserRole.admin, UserRole.billing_officer)),
) -> BillOut:
    bill = db.execute(
        select(Bill).options(selectinload(Bill.allocations)).where(Bill.id == bill_id)
    ).scalar_one_or_none()
    if not bill:
        raise HTTPException(status_code=404, detail="Bill not found.")
    if bill.status == BillStatus.void:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Bill is already void.")
    if bill.allocations:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Cannot void an invoice with recorded cash payments allocated to it.",
        )

    if bill.credit_applied > Decimal("0.00"):
        customer = db.get(Customer, bill.customer_id)
        if customer:
            customer.credit_balance = (money(customer.credit_balance) + money(bill.credit_applied)).quantize(
                Decimal("0.01")
            )

    if bill.meter_reading_id:
        reading = db.get(MeterReading, bill.meter_reading_id)
        if reading:
            reading.is_billed = False

    prev_status = bill.status.value
    bill.status = BillStatus.void
    bill.balance_due = Decimal("0.00")
    record_audit(
        db,
        actor=actor,
        action="bill.voided",
        entity_type="bill",
        entity_id=bill.id,
        entity_ref=bill.invoice_number,
        customer_id=bill.customer_id,
        summary=f"Voided invoice {bill.invoice_number}",
        before_state={"status": prev_status},
        after_state={"status": BillStatus.void.value},
    )
    db.commit()
    return serialize_bill(_load_bill(db, bill.id))
