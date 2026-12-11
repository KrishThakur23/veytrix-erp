"""SAP IS-U integration and IS-U style utility processes.

Integration: status, object links and the sync outbox (enqueue, process, retry).
Processes (work with SAP on or off): meter reading plausibility review, the dunning
procedure, and move-in / move-out.
"""

from __future__ import annotations

import math
from urllib.parse import urlparse

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session, joinedload, selectinload

from app.config import Settings, get_settings
from app.database import get_db
from app.models import (
    DunningNotice,
    DunningNoticeStatus,
    ElectricityConnection,
    MeterReading,
    MeterReadingPlausibility,
    PlausibilityStatus,
    SapIsuObjectLink,
    SapIsuSyncJob,
    SapIsuSyncStatus,
    User,
    UserRole,
)
from app.schemas import (
    DunningNoticeOut,
    DunningRunOut,
    DunningRunRequest,
    MoveInOut,
    MoveInRequest,
    MoveOutOut,
    MoveOutRequest,
    PaginatedResponse,
    PlausibilityCheckOut,
    PlausibilityResolveRequest,
    SapIsuLinkOut,
    SapIsuProcessResultOut,
    SapIsuStatusOut,
    SapIsuSyncJobOut,
    SapIsuSyncRequestOut,
)
from app.services.audit import record_audit
from app.services.auth import require_roles
from app.services.dunning import run_dunning
from app.services.meter_plausibility import resolve_implausible_reading
from app.services.move_in_out import NewMeterSpec, perform_move_in, perform_move_out
from app.services.queries import serialize_connection
from app.services.sap_isu.client import get_client, resolve_mode
from app.services.sap_isu.hooks import notify_entity_changed
from app.services.sap_isu.service import (
    ENTITY_TYPES,
    enqueue_sync,
    process_outbox,
    queue_summary,
    retry_job,
)

router = APIRouter(prefix="/api/v1/sap-isu", tags=["SAP IS-U Integration"])

READ_ROLES = (UserRole.admin, UserRole.billing_officer, UserRole.auditor)
ACT_ROLES = (UserRole.admin, UserRole.billing_officer)


def _page(total: int, page_size: int) -> int:
    return max(1, math.ceil(total / page_size))


def _require_enabled(settings: Settings) -> None:
    if not settings.sap_isu_enabled:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="SAP IS-U integration is disabled. Set SAP_ISU_ENABLED=true to queue and send syncs.",
        )


# ------------------------------------------------------------------ integration


@router.get("/status", response_model=SapIsuStatusOut)
def get_integration_status(
    probe: bool = Query(default=False, description="Also test the connection to SAP (CSRF token fetch)."),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
    _actor: User = Depends(require_roles(*READ_ROLES)),
) -> SapIsuStatusOut:
    resolved = resolve_mode(settings)
    summary = queue_summary(db)
    connection_probe = None
    if probe and settings.sap_isu_enabled:
        client = get_client(settings)
        try:
            connection_probe = client.get_status(probe=True)
        finally:
            client.close()
    # Never expose credentials: only whether they are configured, and the host name.
    return SapIsuStatusOut(
        enabled=settings.sap_isu_enabled,
        configured_mode=resolved.configured_mode,
        effective_mode=resolved.effective_mode,
        fallback_reason=resolved.fallback_reason,
        base_url_host=urlparse(settings.sap_isu_base_url.strip()).hostname or None,
        sap_client=settings.sap_isu_client or None,
        company_code=settings.sap_isu_company_code or None,
        division=settings.sap_isu_division,
        credentials_configured=bool(
            settings.sap_isu_username.strip() and settings.sap_isu_password.get_secret_value()
        ),
        verify_ssl=settings.sap_isu_verify_ssl,
        timeout_seconds=settings.sap_isu_timeout_seconds,
        queue_counts=summary["counts"],
        last_successful_sync_at=summary["last_successful_sync_at"],
        last_error=summary["last_error"],
        link_count=summary["link_count"],
        connection_probe=connection_probe,
    )


@router.get("/links", response_model=PaginatedResponse[SapIsuLinkOut])
def list_object_links(
    local_entity_type: str | None = Query(default=None),
    local_entity_id: int | None = Query(default=None),
    sap_object_type: str | None = Query(default=None),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=200),
    db: Session = Depends(get_db),
    _actor: User = Depends(require_roles(*READ_ROLES)),
) -> PaginatedResponse[SapIsuLinkOut]:
    filters = []
    if local_entity_type:
        filters.append(SapIsuObjectLink.local_entity_type == local_entity_type)
    if local_entity_id is not None:
        filters.append(SapIsuObjectLink.local_entity_id == local_entity_id)
    if sap_object_type:
        filters.append(SapIsuObjectLink.sap_object_type == sap_object_type)
    total = int(db.execute(select(func.count(SapIsuObjectLink.id)).where(*filters)).scalar_one())
    rows = db.execute(
        select(SapIsuObjectLink)
        .where(*filters)
        .order_by(SapIsuObjectLink.last_synced_at.desc(), SapIsuObjectLink.id.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    ).scalars()
    return PaginatedResponse(
        items=[SapIsuLinkOut.model_validate(r) for r in rows],
        total=total,
        page=page,
        page_size=page_size,
        total_pages=_page(total, page_size),
    )


@router.get("/sync-jobs", response_model=PaginatedResponse[SapIsuSyncJobOut])
def list_sync_jobs(
    job_status: SapIsuSyncStatus | None = Query(default=None, alias="status"),
    entity_type: str | None = Query(default=None),
    entity_id: int | None = Query(default=None),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=200),
    db: Session = Depends(get_db),
    _actor: User = Depends(require_roles(*READ_ROLES)),
) -> PaginatedResponse[SapIsuSyncJobOut]:
    filters = []
    if job_status is not None:
        filters.append(SapIsuSyncJob.status == job_status)
    if entity_type:
        filters.append(SapIsuSyncJob.entity_type == entity_type)
    if entity_id is not None:
        filters.append(SapIsuSyncJob.entity_id == entity_id)
    total = int(db.execute(select(func.count(SapIsuSyncJob.id)).where(*filters)).scalar_one())
    rows = db.execute(
        select(SapIsuSyncJob)
        .where(*filters)
        .order_by(SapIsuSyncJob.id.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    ).scalars()
    return PaginatedResponse(
        items=[SapIsuSyncJobOut.model_validate(r) for r in rows],
        total=total,
        page=page,
        page_size=page_size,
        total_pages=_page(total, page_size),
    )


@router.post("/sync/{entity_type}/{entity_id}", response_model=SapIsuSyncRequestOut, status_code=status.HTTP_202_ACCEPTED)
def request_sync(
    entity_type: str,
    entity_id: int,
    process_now: bool = Query(default=False, description="Process the queue right after enqueueing."),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
    actor: User = Depends(require_roles(*ACT_ROLES)),
) -> SapIsuSyncRequestOut:
    _require_enabled(settings)
    if entity_type not in ENTITY_TYPES:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=f"Unknown entity type '{entity_type}'. Expected one of: {', '.join(ENTITY_TYPES)}.",
        )
    before = set(db.execute(select(SapIsuSyncJob.id)).scalars())
    try:
        job = enqueue_sync(db, entity_type, entity_id, requested_by=actor.email)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    queued = sorted(set(db.execute(select(SapIsuSyncJob.id)).scalars()) - before)
    record_audit(
        db,
        actor=actor,
        action="sap_isu.sync_requested",
        entity_type=entity_type,
        entity_id=entity_id,
        entity_ref=f"job#{job.id}",
        summary=f"Queued SAP IS-U sync of {entity_type} #{entity_id} (job #{job.id})",
        after_state={"job_id": job.id, "new_jobs": queued},
    )
    result = None
    if process_now:
        result = SapIsuProcessResultOut(**process_outbox(db, settings=settings))
    db.commit()
    db.refresh(job)
    return SapIsuSyncRequestOut(job=SapIsuSyncJobOut.model_validate(job), queued_job_ids=queued, process_result=result)


@router.post("/sync-jobs/process", response_model=SapIsuProcessResultOut)
def process_sync_queue(
    limit: int = Query(default=50, ge=1, le=500),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
    actor: User = Depends(require_roles(*ACT_ROLES)),
) -> SapIsuProcessResultOut:
    _require_enabled(settings)
    result = process_outbox(db, limit=limit, settings=settings)
    record_audit(
        db,
        actor=actor,
        action="sap_isu.outbox_processed",
        entity_type="sap_isu_sync_job",
        summary=(
            f"Processed SAP IS-U queue ({result['effective_mode']}): {result['succeeded']} ok, "
            f"{result['failed']} failed, {result['dead']} dead, {result['waiting']} waiting"
        ),
        after_state={k: v for k, v in result.items() if k != "job_ids"},
    )
    db.commit()
    return SapIsuProcessResultOut(**result)


@router.post("/sync-jobs/{job_id}/retry", response_model=SapIsuSyncJobOut)
def retry_sync_job(
    job_id: int,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
    actor: User = Depends(require_roles(*ACT_ROLES)),
) -> SapIsuSyncJobOut:
    _require_enabled(settings)
    job = db.get(SapIsuSyncJob, job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Sync job not found.")
    before = job.status.value
    try:
        retry_job(db, job)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    record_audit(
        db,
        actor=actor,
        action="sap_isu.job_retried",
        entity_type="sap_isu_sync_job",
        entity_id=job.id,
        summary=f"Re-queued SAP IS-U sync job #{job.id} ({job.entity_type} #{job.entity_id})",
        before_state={"status": before},
        after_state={"status": job.status.value},
    )
    db.commit()
    db.refresh(job)
    return SapIsuSyncJobOut.model_validate(job)


# ---------------------------------------------------------------------- dunning


def _serialize_notice(notice: DunningNotice) -> DunningNoticeOut:
    out = DunningNoticeOut.model_validate(notice)
    if notice.bill is not None:
        out.invoice_number = notice.bill.invoice_number
        out.bill_status = notice.bill.status
    if notice.customer is not None:
        out.customer_name = notice.customer.full_name
    if notice.connection is not None:
        out.connection_account_number = notice.connection.account_number
    return out


@router.post("/dunning/run", response_model=DunningRunOut)
def run_dunning_procedure(
    payload: DunningRunRequest,
    db: Session = Depends(get_db),
    actor: User = Depends(require_roles(*ACT_ROLES)),
) -> DunningRunOut:
    result = run_dunning(db, actor=actor, as_of_date=payload.as_of_date)
    record_audit(
        db,
        actor=actor,
        action="dunning.run",
        entity_type="dunning_notice",
        entity_ref=result.run_reference,
        summary=(
            f"Dunning run {result.run_reference} (as of {result.as_of_date}): "
            f"{len(result.notices)} notices, {len(result.work_orders_created)} disconnection orders"
        ),
        after_state={
            "bills_evaluated": result.bills_evaluated,
            "notices_by_level": result.notices_by_level,
            "work_orders": [wo.work_order_number for wo in result.work_orders_created],
            "cleared_notices": result.cleared_notices,
        },
    )
    db.commit()
    notices = [
        db.execute(
            select(DunningNotice)
            .options(joinedload(DunningNotice.bill), joinedload(DunningNotice.customer), joinedload(DunningNotice.connection))
            .where(DunningNotice.id == n.id)
        ).scalar_one()
        for n in result.notices
    ]
    return DunningRunOut(
        run_reference=result.run_reference,
        as_of_date=result.as_of_date,
        bills_evaluated=result.bills_evaluated,
        notices_created=len(result.notices),
        notices_by_level={str(k): v for k, v in result.notices_by_level.items()},
        work_orders_created=[wo.work_order_number for wo in result.work_orders_created],
        cleared_notices=result.cleared_notices,
        notices=[_serialize_notice(n) for n in notices],
    )


@router.get("/dunning/notices", response_model=PaginatedResponse[DunningNoticeOut])
def list_dunning_notices(
    level: int | None = Query(default=None, ge=1, le=3),
    notice_status: DunningNoticeStatus | None = Query(default=None, alias="status"),
    customer_id: int | None = Query(default=None),
    bill_id: int | None = Query(default=None),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=200),
    db: Session = Depends(get_db),
    _actor: User = Depends(require_roles(*READ_ROLES)),
) -> PaginatedResponse[DunningNoticeOut]:
    filters = []
    if level is not None:
        filters.append(DunningNotice.dunning_level == level)
    if notice_status is not None:
        filters.append(DunningNotice.status == notice_status)
    if customer_id is not None:
        filters.append(DunningNotice.customer_id == customer_id)
    if bill_id is not None:
        filters.append(DunningNotice.bill_id == bill_id)
    total = int(db.execute(select(func.count(DunningNotice.id)).where(*filters)).scalar_one())
    rows = db.execute(
        select(DunningNotice)
        .options(joinedload(DunningNotice.bill), joinedload(DunningNotice.customer), joinedload(DunningNotice.connection))
        .where(*filters)
        .order_by(DunningNotice.issued_at.desc(), DunningNotice.id.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    ).scalars()
    return PaginatedResponse(
        items=[_serialize_notice(n) for n in rows],
        total=total,
        page=page,
        page_size=page_size,
        total_pages=_page(total, page_size),
    )


# ----------------------------------------------------------------- plausibility


def _load_check(db: Session, check_filter) -> MeterReadingPlausibility | None:  # type: ignore[no-untyped-def]
    return db.execute(
        select(MeterReadingPlausibility)
        .options(
            joinedload(MeterReadingPlausibility.meter_reading).joinedload(MeterReading.meter),
            joinedload(MeterReadingPlausibility.meter_reading)
            .joinedload(MeterReading.connection)
            .joinedload(ElectricityConnection.customer),
        )
        .where(check_filter)
    ).scalar_one_or_none()


def _serialize_check(check: MeterReadingPlausibility) -> PlausibilityCheckOut:
    out = PlausibilityCheckOut.model_validate(check)
    reading = check.meter_reading
    if reading is not None:
        out.billing_period = reading.billing_period
        out.reading_date = reading.reading_date
        out.reading_reason = reading.reading_reason
        out.current_reading_kwh = reading.current_reading_kwh
        if reading.meter is not None:
            out.meter_serial = reading.meter.meter_serial
        if reading.connection is not None:
            out.connection_account_number = reading.connection.account_number
            if reading.connection.customer is not None:
                out.customer_name = reading.connection.customer.full_name
    return out


@router.get("/plausibility/implausible", response_model=PaginatedResponse[PlausibilityCheckOut])
def list_implausible_readings(
    include_resolved: bool = Query(default=False, description="Also list approved/corrected readings."),
    connection_id: int | None = Query(default=None),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=200),
    db: Session = Depends(get_db),
    _actor: User = Depends(require_roles(*READ_ROLES)),
) -> PaginatedResponse[PlausibilityCheckOut]:
    statuses = [PlausibilityStatus.implausible]
    if include_resolved:
        statuses += [PlausibilityStatus.approved, PlausibilityStatus.corrected]
    filters = [MeterReadingPlausibility.status.in_(statuses)]
    if connection_id is not None:
        filters.append(MeterReadingPlausibility.connection_id == connection_id)
    total = int(db.execute(select(func.count(MeterReadingPlausibility.id)).where(*filters)).scalar_one())
    rows = db.execute(
        select(MeterReadingPlausibility)
        .options(
            selectinload(MeterReadingPlausibility.meter_reading).selectinload(MeterReading.meter),
            selectinload(MeterReadingPlausibility.meter_reading)
            .selectinload(MeterReading.connection)
            .selectinload(ElectricityConnection.customer),
        )
        .where(*filters)
        .order_by(MeterReadingPlausibility.checked_at.desc(), MeterReadingPlausibility.id.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    ).scalars()
    return PaginatedResponse(
        items=[_serialize_check(c) for c in rows],
        total=total,
        page=page,
        page_size=page_size,
        total_pages=_page(total, page_size),
    )


@router.post("/plausibility/{reading_id}/resolve", response_model=PlausibilityCheckOut)
def resolve_plausibility(
    reading_id: int,
    payload: PlausibilityResolveRequest,
    db: Session = Depends(get_db),
    actor: User = Depends(require_roles(*ACT_ROLES)),
) -> PlausibilityCheckOut:
    check = _load_check(db, MeterReadingPlausibility.meter_reading_id == reading_id)
    if check is None:
        raise HTTPException(status_code=404, detail="No plausibility result for this meter reading.")
    before = {"status": check.status.value, "current_reading_kwh": check.meter_reading.current_reading_kwh}
    resolve_implausible_reading(
        db,
        check,
        action=payload.action,
        actor=actor,
        corrected_reading_kwh=payload.corrected_reading_kwh,
        note=payload.note,
    )
    reading = check.meter_reading
    record_audit(
        db,
        actor=actor,
        action=f"meter_reading.plausibility_{check.status.value}",
        entity_type="meter_reading",
        entity_id=reading.id,
        entity_ref=f"{reading.meter.meter_serial}:{reading.billing_period}",
        customer_id=reading.connection.customer_id,
        summary=f"Implausible reading #{reading.id} {check.status.value}: {(payload.note or '').strip()}"[:255],
        before_state=before,
        after_state={
            "status": check.status.value,
            "current_reading_kwh": reading.current_reading_kwh,
            "consumption_kwh": reading.consumption_kwh,
        },
    )
    db.commit()
    notify_entity_changed(db, "meter_reading", reading_id, actor_email=actor.email)
    refreshed = _load_check(db, MeterReadingPlausibility.meter_reading_id == reading_id)
    return _serialize_check(refreshed)  # type: ignore[arg-type]


# ------------------------------------------------------------- move-in / out


@router.post("/move-in", response_model=MoveInOut, status_code=status.HTTP_201_CREATED)
def move_in(
    payload: MoveInRequest,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
    actor: User = Depends(require_roles(*ACT_ROLES)),
) -> MoveInOut:
    result = perform_move_in(
        db,
        actor=actor,
        customer_id=payload.customer_id,
        move_in_date=payload.move_in_date,
        initial_reading_kwh=payload.initial_reading_kwh,
        premise_connection_id=payload.premise_connection_id,
        connection_type=payload.connection_type,
        service_address=payload.service_address,
        feeder_zone=payload.feeder_zone,
        sanctioned_load_kw=payload.sanctioned_load_kw,
        tariff_plan_id=payload.tariff_plan_id,
        meter_id=payload.meter_id,
        new_meter=NewMeterSpec(**payload.new_meter.model_dump()) if payload.new_meter else None,
        notes=payload.notes,
    )
    conn_id, meter_id, reading_id = result.connection.id, result.meter.id, result.reading.id
    meter_serial, initial = result.meter.meter_serial, result.reading.current_reading_kwh
    db.commit()
    notify_entity_changed(db, "connection", conn_id, actor_email=actor.email)
    notify_entity_changed(db, "meter", meter_id, actor_email=actor.email)
    notify_entity_changed(db, "meter_reading", reading_id, actor_email=actor.email)
    conn = db.execute(
        select(ElectricityConnection)
        .options(
            joinedload(ElectricityConnection.customer),
            joinedload(ElectricityConnection.tariff_plan),
            selectinload(ElectricityConnection.meters),
        )
        .where(ElectricityConnection.id == conn_id)
    ).scalar_one()
    return MoveInOut(
        connection=serialize_connection(conn),
        meter_id=meter_id,
        meter_serial=meter_serial,
        move_in_reading_id=reading_id,
        initial_reading_kwh=initial,
        sap_sync_queued=settings.sap_isu_enabled,
    )


@router.post("/move-out", response_model=MoveOutOut)
def move_out(
    payload: MoveOutRequest,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
    actor: User = Depends(require_roles(*ACT_ROLES)),
) -> MoveOutOut:
    result = perform_move_out(
        db,
        actor=actor,
        connection_id=payload.connection_id,
        move_out_date=payload.move_out_date,
        final_reading_kwh=payload.final_reading_kwh,
        reason=payload.reason,
        generate_final_bill=payload.generate_final_bill,
    )
    conn, reading, bill = result.connection, result.reading, result.bill
    out = MoveOutOut(
        connection_id=conn.id,
        account_number=conn.account_number,
        status=conn.status,
        final_reading_id=reading.id if reading else None,
        final_reading_kwh=reading.current_reading_kwh if reading else None,
        consumption_kwh=reading.consumption_kwh if reading else None,
        plausibility_status=result.plausibility.status if result.plausibility else None,
        final_billing_status=result.final_billing_status,
        final_billing_note=result.final_billing_note,
        final_bill_id=bill.id if bill else None,
        final_invoice_number=bill.invoice_number if bill else None,
        final_bill_total=bill.total_amount if bill else None,
        sap_sync_queued=settings.sap_isu_enabled,
    )
    meter_id = reading.meter_id if reading else None
    db.commit()
    if reading is not None:
        notify_entity_changed(db, "meter_reading", out.final_reading_id, actor_email=actor.email)  # type: ignore[arg-type]
        notify_entity_changed(db, "meter", meter_id, actor_email=actor.email)  # type: ignore[arg-type]
    if bill is not None:
        notify_entity_changed(db, "bill", out.final_bill_id, actor_email=actor.email)  # type: ignore[arg-type]
    notify_entity_changed(db, "connection", out.connection_id, operation="move_out", actor_email=actor.email)
    return out
