"""SAP IS-U sync outbox.

Local changes are queued as ``SapIsuSyncJob`` rows and pushed by ``process_outbox``.
Each job maps the *current* state of its record (so a retry sends fresh data), calls the
connector, and stores the returned SAP keys as ``SapIsuObjectLink`` rows.

Dependencies follow the IS-U object model: a business partner / contract account must
exist before a contract, an installation before a device is installed, a device before
a meter reading result, a contract before a billing document, and the billing documents
before the payment that clears them. ``enqueue_sync`` queues missing parents first, and
``process_outbox`` handles jobs parent-first; a job whose parent is still missing is put
in status ``waiting`` (no attempt is counted) until the parent has synced.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Any

from sqlalchemy import case, func, select
from sqlalchemy.orm import Session

from app.config import Settings, get_settings
from app.models import (
    Bill,
    Customer,
    ElectricityConnection,
    Meter,
    MeterReading,
    MeterReadingPlausibility,
    Payment,
    PlausibilityStatus,
    SapIsuObjectLink,
    SapIsuSyncJob,
    SapIsuSyncStatus,
)
from app.services.sap_isu import mapping as m
from app.services.sap_isu.client import SapIsuClient, SapIsuError, get_client

logger = logging.getLogger(__name__)

ENTITY_MODELS: dict[str, type] = {
    "customer": Customer,
    "connection": ElectricityConnection,
    "meter": Meter,
    "meter_reading": MeterReading,
    "bill": Bill,
    "payment": Payment,
}
ENTITY_TYPES = tuple(ENTITY_MODELS)
# Parents sort first so one processing run can create a whole chain.
ENTITY_RANK = {name: rank for rank, name in enumerate(ENTITY_TYPES)}
OPERATIONS = ("upsert", "move_out")
OPEN_STATUSES = (SapIsuSyncStatus.pending, SapIsuSyncStatus.waiting, SapIsuSyncStatus.failed)
MAX_BACKOFF_SECONDS = 6 * 60 * 60


class SapIsuSyncDisabled(RuntimeError):
    """Raised when a sync action is requested while SAP_ISU_ENABLED is false."""


def _now() -> datetime:
    return datetime.now(timezone.utc)


# ----------------------------------------------------------------------- links


def get_link(db: Session, entity_type: str, entity_id: int, sap_object_type: str) -> SapIsuObjectLink | None:
    return db.execute(
        select(SapIsuObjectLink).where(
            SapIsuObjectLink.local_entity_type == entity_type,
            SapIsuObjectLink.local_entity_id == entity_id,
            SapIsuObjectLink.sap_object_type == sap_object_type,
        )
    ).scalar_one_or_none()


def link_key(db: Session, entity_type: str, entity_id: int, sap_object_type: str) -> str | None:
    link = get_link(db, entity_type, entity_id, sap_object_type)
    return link.sap_key if link else None


def _save_link(db: Session, entity_type: str, entity_id: int, sap_object_type: str, key: str, now: datetime) -> None:
    link = get_link(db, entity_type, entity_id, sap_object_type)
    if link is None:
        db.add(
            SapIsuObjectLink(
                local_entity_type=entity_type,
                local_entity_id=entity_id,
                sap_object_type=sap_object_type,
                sap_key=key,
                last_synced_at=now,
                created_at=now,
            )
        )
    else:
        link.sap_key = key
        link.last_synced_at = now
    db.flush()


# ---------------------------------------------------------------- dependencies


def required_parents(db: Session, entity_type: str, entity: Any, operation: str = "upsert") -> list[tuple[str, int, str]]:
    """(parent entity type, parent id, SAP object that must already exist) per dependency."""
    if entity_type == "connection":
        if operation == "move_out":
            return [("connection", entity.id, m.CONTRACT)]
        return [("customer", entity.customer_id, m.CONTRACT_ACCOUNT)]
    if entity_type == "meter":
        return [("connection", entity.connection_id, m.INSTALLATION)] if entity.connection_id else []
    if entity_type == "meter_reading":
        return [("meter", entity.meter_id, m.DEVICE)]
    if entity_type == "bill":
        return [("connection", entity.connection_id, m.CONTRACT)]
    if entity_type == "payment":
        parents = [("customer", entity.customer_id, m.CONTRACT_ACCOUNT)]
        parents += [("bill", alloc.bill_id, m.PRINT_DOCUMENT) for alloc in entity.allocations]
        return parents
    return []


def _open_job(db: Session, entity_type: str, entity_id: int, operation: str) -> SapIsuSyncJob | None:
    return db.execute(
        select(SapIsuSyncJob)
        .where(
            SapIsuSyncJob.entity_type == entity_type,
            SapIsuSyncJob.entity_id == entity_id,
            SapIsuSyncJob.operation == operation,
            SapIsuSyncJob.status.in_(OPEN_STATUSES),
        )
        .order_by(SapIsuSyncJob.id.desc())
        .limit(1)
    ).scalar_one_or_none()


def _load_entity(db: Session, entity_type: str, entity_id: int) -> Any:
    model = ENTITY_MODELS.get(entity_type)
    return db.get(model, entity_id) if model else None


# ---------------------------------------------------------------------- enqueue


def enqueue_sync(
    db: Session,
    entity_type: str,
    entity_id: int,
    *,
    operation: str = "upsert",
    requested_by: str | None = None,
    include_parents: bool = True,
    now: datetime | None = None,
) -> SapIsuSyncJob:
    """Queue a record for SAP (idempotent while a job for it is still open).

    Raises ValueError for an unknown entity type/operation and LookupError when the
    record does not exist.
    """
    if entity_type not in ENTITY_MODELS:
        raise ValueError(f"Unknown entity type {entity_type!r}. Expected one of: {', '.join(ENTITY_TYPES)}.")
    if operation not in OPERATIONS or (operation == "move_out" and entity_type != "connection"):
        raise ValueError(f"Unsupported operation {operation!r} for {entity_type}.")
    entity = _load_entity(db, entity_type, entity_id)
    if entity is None:
        raise LookupError(f"{entity_type} #{entity_id} not found.")
    now = now or _now()

    if include_parents:
        for parent_type, parent_id, sap_object in required_parents(db, entity_type, entity, operation):
            if link_key(db, parent_type, parent_id, sap_object):
                continue
            if parent_type == entity_type and parent_id == entity_id:
                enqueue_sync(db, parent_type, parent_id, operation="upsert", requested_by=requested_by, now=now)
            elif _open_job(db, parent_type, parent_id, "upsert") is None:
                enqueue_sync(db, parent_type, parent_id, requested_by=requested_by, now=now)

    existing = _open_job(db, entity_type, entity_id, operation)
    if existing is not None:
        existing.next_attempt_at = now
        if requested_by:
            existing.requested_by = requested_by
        db.flush()
        return existing

    job = SapIsuSyncJob(
        entity_type=entity_type,
        entity_id=entity_id,
        operation=operation,
        status=SapIsuSyncStatus.pending,
        attempts=0,
        next_attempt_at=now,
        requested_by=requested_by,
        created_at=now,
        updated_at=now,
    )
    db.add(job)
    db.flush()
    return job


def retry_job(db: Session, job: SapIsuSyncJob, *, now: datetime | None = None) -> SapIsuSyncJob:
    """Put a failed/dead/waiting job back in the queue for an immediate attempt."""
    if job.status == SapIsuSyncStatus.success:
        raise ValueError("Job already succeeded; queue a new sync for the record instead.")
    if job.status == SapIsuSyncStatus.dead:
        job.attempts = 0
    job.status = SapIsuSyncStatus.pending
    job.next_attempt_at = now or _now()
    job.last_error = None
    db.flush()
    return job


# ---------------------------------------------------------------------- handlers

Handler = Callable[[Session, Any, SapIsuClient, Settings, datetime], tuple[str, dict[str, Any]]]


def _require_key(db: Session, entity_type: str, entity_id: int, sap_object: str) -> str:
    key = link_key(db, entity_type, entity_id, sap_object)
    if not key:
        raise SapIsuError(f"Missing SAP {sap_object} for {entity_type} #{entity_id}.", retryable=True)
    return key


def _sync_customer(db: Session, customer: Customer, client: SapIsuClient, settings: Settings, now: datetime):  # type: ignore[no-untyped-def]
    ref = ("customer", customer.id)
    category = m.infer_bp_category([c.connection_type for c in customer.connections])
    bp_payload = m.map_business_partner(customer, bp_category=category, country=settings.sap_isu_country)
    bp_key = client.upsert_business_partner(
        bp_payload, existing_key=link_key(db, *ref, m.BUSINESS_PARTNER), local_ref=ref
    )
    _save_link(db, *ref, m.BUSINESS_PARTNER, bp_key, now)

    ca_payload = m.map_contract_account(
        customer, business_partner_key=bp_key, company_code=settings.sap_isu_company_code
    )
    ca_key = client.upsert_contract_account(
        ca_payload, existing_key=link_key(db, *ref, m.CONTRACT_ACCOUNT), local_ref=ref
    )
    _save_link(db, *ref, m.CONTRACT_ACCOUNT, ca_key, now)
    return bp_key, {m.BUSINESS_PARTNER: bp_payload, m.CONTRACT_ACCOUNT: ca_payload}


def _sync_connection(db: Session, conn: ElectricityConnection, client: SapIsuClient, settings: Settings, now: datetime):  # type: ignore[no-untyped-def]
    ref = ("connection", conn.id)
    ca_key = _require_key(db, "customer", conn.customer_id, m.CONTRACT_ACCOUNT)

    co_payload = m.map_connection_object(conn)
    co_key = client.upsert_connection_object(
        co_payload, existing_key=link_key(db, *ref, m.CONNECTION_OBJECT), local_ref=ref
    )
    _save_link(db, *ref, m.CONNECTION_OBJECT, co_key, now)

    premise_payload = m.map_premise(conn, connection_object_key=co_key)
    premise_key = client.upsert_premise(premise_payload, existing_key=link_key(db, *ref, m.PREMISE), local_ref=ref)
    _save_link(db, *ref, m.PREMISE, premise_key, now)

    inst_payload = m.map_installation(conn, premise_key=premise_key, division=settings.sap_isu_division)
    inst_key = client.upsert_installation(
        inst_payload, existing_key=link_key(db, *ref, m.INSTALLATION), local_ref=ref
    )
    _save_link(db, *ref, m.INSTALLATION, inst_key, now)

    contract_payload = m.map_contract(
        conn,
        contract_account_key=ca_key,
        installation_key=inst_key,
        division=settings.sap_isu_division,
        company_code=settings.sap_isu_company_code,
        move_out_date=m.contract_move_out_date(conn),
    )
    contract_key = client.upsert_contract(
        contract_payload, existing_key=link_key(db, *ref, m.CONTRACT), local_ref=ref
    )
    _save_link(db, *ref, m.CONTRACT, contract_key, now)
    return contract_key, {
        m.CONNECTION_OBJECT: co_payload,
        m.PREMISE: premise_payload,
        m.INSTALLATION: inst_payload,
        m.CONTRACT: contract_payload,
    }


def _move_out_connection(db: Session, conn: ElectricityConnection, client: SapIsuClient, settings: Settings, now: datetime):  # type: ignore[no-untyped-def]
    move_out = m.contract_move_out_date(conn)
    if move_out is None:
        raise SapIsuError(f"Connection {conn.account_number} is not closed; nothing to move out.", retryable=False)
    contract_key = _require_key(db, "connection", conn.id, m.CONTRACT)
    payload = m.map_contract(
        conn,
        contract_account_key=_require_key(db, "customer", conn.customer_id, m.CONTRACT_ACCOUNT),
        installation_key=_require_key(db, "connection", conn.id, m.INSTALLATION),
        division=settings.sap_isu_division,
        company_code=settings.sap_isu_company_code,
        move_out_date=move_out,
    )
    client.end_contract(contract_key, payload)
    _save_link(db, "connection", conn.id, m.CONTRACT, contract_key, now)
    return contract_key, {m.CONTRACT: payload}


def _sync_meter(db: Session, meter: Meter, client: SapIsuClient, settings: Settings, now: datetime):  # type: ignore[no-untyped-def]
    ref = ("meter", meter.id)
    inst_key = link_key(db, "connection", meter.connection_id, m.INSTALLATION) if meter.connection_id else None
    payload = m.map_device(meter, installation_key=inst_key)
    key = client.upsert_device(payload, existing_key=link_key(db, *ref, m.DEVICE), local_ref=ref)
    _save_link(db, *ref, m.DEVICE, key, now)
    return key, {m.DEVICE: payload}


def _sync_reading(db: Session, reading: MeterReading, client: SapIsuClient, settings: Settings, now: datetime):  # type: ignore[no-untyped-def]
    ref = ("meter_reading", reading.id)
    device_key = _require_key(db, "meter", reading.meter_id, m.DEVICE)
    check = _plausibility(db, reading.id)
    note = None
    if check is not None and check.status in (PlausibilityStatus.approved, PlausibilityStatus.corrected):
        note = f"Plausibility {check.status.value} in ERP"[:40]
    payload = m.map_meter_reading(
        reading, device_key=device_key, serial_number=reading.meter.meter_serial, implausible_note=note
    )
    key = client.upload_meter_reading(
        payload, existing_key=link_key(db, *ref, m.METER_READING_DOCUMENT), local_ref=ref
    )
    _save_link(db, *ref, m.METER_READING_DOCUMENT, key, now)
    return key, {m.METER_READING_DOCUMENT: payload}


def _sync_bill(db: Session, bill: Bill, client: SapIsuClient, settings: Settings, now: datetime):  # type: ignore[no-untyped-def]
    ref = ("bill", bill.id)
    payload = m.map_billing_document(
        bill,
        contract_account_key=_require_key(db, "customer", bill.customer_id, m.CONTRACT_ACCOUNT),
        contract_key=_require_key(db, "connection", bill.connection_id, m.CONTRACT),
        currency=settings.sap_isu_currency,
    )
    key = client.post_billing_document(payload, existing_key=link_key(db, *ref, m.PRINT_DOCUMENT), local_ref=ref)
    _save_link(db, *ref, m.PRINT_DOCUMENT, key, now)
    return key, {m.PRINT_DOCUMENT: payload}


def _sync_payment(db: Session, payment: Payment, client: SapIsuClient, settings: Settings, now: datetime):  # type: ignore[no-untyped-def]
    ref = ("payment", payment.id)
    cleared: list[tuple[str, str, Decimal]] = [
        (_require_key(db, "bill", alloc.bill_id, m.PRINT_DOCUMENT), alloc.bill.invoice_number, alloc.allocated_amount)
        for alloc in payment.allocations
    ]
    payload = m.map_payment(
        payment,
        contract_account_key=_require_key(db, "customer", payment.customer_id, m.CONTRACT_ACCOUNT),
        cleared_documents=cleared,
        currency=settings.sap_isu_currency,
    )
    key = client.post_payment(payload, existing_key=link_key(db, *ref, m.PAYMENT_DOCUMENT), local_ref=ref)
    _save_link(db, *ref, m.PAYMENT_DOCUMENT, key, now)
    return key, {m.PAYMENT_DOCUMENT: payload}


HANDLERS: dict[tuple[str, str], Handler] = {
    ("customer", "upsert"): _sync_customer,
    ("connection", "upsert"): _sync_connection,
    ("connection", "move_out"): _move_out_connection,
    ("meter", "upsert"): _sync_meter,
    ("meter_reading", "upsert"): _sync_reading,
    ("bill", "upsert"): _sync_bill,
    ("payment", "upsert"): _sync_payment,
}


def _plausibility(db: Session, reading_id: int) -> MeterReadingPlausibility | None:
    return db.execute(
        select(MeterReadingPlausibility).where(MeterReadingPlausibility.meter_reading_id == reading_id)
    ).scalar_one_or_none()


# ---------------------------------------------------------------------- process


def _backoff_seconds(settings: Settings, attempts: int) -> int:
    base = max(1, settings.sap_isu_retry_base_seconds)
    return int(min(base * (2 ** max(0, attempts - 1)), MAX_BACKOFF_SECONDS))


def _mark_failure(job: SapIsuSyncJob, message: str, *, retryable: bool, settings: Settings, now: datetime) -> str:
    job.last_error = message[:2000]
    if not retryable or job.attempts >= max(1, settings.sap_isu_max_attempts):
        job.status = SapIsuSyncStatus.dead
        return "dead"
    job.status = SapIsuSyncStatus.failed
    job.next_attempt_at = now + timedelta(seconds=_backoff_seconds(settings, job.attempts))
    return "failed"


def _process_job(db: Session, job: SapIsuSyncJob, client: SapIsuClient, settings: Settings, now: datetime) -> str:
    entity = _load_entity(db, job.entity_type, job.entity_id)
    if entity is None:
        job.attempts += 1
        return _mark_failure(job, "Local record no longer exists.", retryable=False, settings=settings, now=now)

    missing = [
        (ptype, pid, obj)
        for ptype, pid, obj in required_parents(db, job.entity_type, entity, job.operation)
        if not link_key(db, ptype, pid, obj)
    ]
    if missing:
        notes = []
        for ptype, pid, obj in missing:
            parent_job = _open_job(db, ptype, pid, "upsert")
            if parent_job is None:
                dead = db.execute(
                    select(SapIsuSyncJob.id).where(
                        SapIsuSyncJob.entity_type == ptype,
                        SapIsuSyncJob.entity_id == pid,
                        SapIsuSyncJob.status == SapIsuSyncStatus.dead,
                    ).limit(1)
                ).scalar_one_or_none()
                if dead is not None:
                    notes.append(f"{ptype} #{pid} ({obj}) failed permanently in job #{dead}; retry that job")
                    continue
                parent_job = enqueue_sync(db, ptype, pid, requested_by=job.requested_by, now=now)
            notes.append(f"{ptype} #{pid} ({obj}) via job #{parent_job.id}")
        job.status = SapIsuSyncStatus.waiting
        job.next_attempt_at = now
        job.last_error = "Waiting for parent object(s): " + "; ".join(notes)
        return "waiting"

    if job.entity_type == "meter_reading":
        check = _plausibility(db, entity.id)
        if check is not None and check.status == PlausibilityStatus.implausible:
            job.status = SapIsuSyncStatus.waiting
            job.next_attempt_at = now
            job.last_error = "Reading is flagged implausible; approve or correct it before upload."
            return "waiting"

    handler = HANDLERS[(job.entity_type, job.operation)]
    job.attempts += 1
    try:
        key, payload = handler(db, entity, client, settings, now)
    except SapIsuError as exc:
        return _mark_failure(job, exc.message, retryable=exc.retryable, settings=settings, now=now)
    except Exception as exc:  # noqa: BLE001 - one bad record must not stop the queue
        logger.exception("SAP IS-U sync job %s failed unexpectedly", job.id)
        return _mark_failure(job, f"{type(exc).__name__}: {exc}", retryable=True, settings=settings, now=now)

    job.status = SapIsuSyncStatus.success
    job.sap_key = key
    job.payload = payload
    job.last_error = None
    job.completed_at = now
    return "success"


def process_outbox(
    db: Session,
    *,
    limit: int = 50,
    client: SapIsuClient | None = None,
    settings: Settings | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Process due jobs parent-first. The caller commits."""
    settings = settings or get_settings()
    now = now or _now()
    own_client = client is None
    client = client or get_client(settings)
    rank = case(ENTITY_RANK, value=SapIsuSyncJob.entity_type, else_=len(ENTITY_RANK))
    counts = {"success": 0, "failed": 0, "dead": 0, "waiting": 0}
    visited: list[int] = []
    try:
        while len(visited) < limit:
            stmt = select(SapIsuSyncJob).where(
                SapIsuSyncJob.status.in_(OPEN_STATUSES),
                SapIsuSyncJob.next_attempt_at <= now,
            )
            if visited:
                stmt = stmt.where(SapIsuSyncJob.id.not_in(visited))
            job = db.execute(stmt.order_by(rank, SapIsuSyncJob.id).limit(1)).scalar_one_or_none()
            if job is None:
                break
            visited.append(job.id)
            outcome = _process_job(db, job, client, settings, now)
            job.updated_at = now
            counts[outcome] += 1
            db.flush()
    finally:
        if own_client:
            client.close()
    return {
        "processed": len(visited),
        "succeeded": counts["success"],
        "failed": counts["failed"],
        "dead": counts["dead"],
        "waiting": counts["waiting"],
        "effective_mode": client.mode,
        "job_ids": visited,
    }


def queue_summary(db: Session) -> dict[str, Any]:
    rows = db.execute(select(SapIsuSyncJob.status, func.count(SapIsuSyncJob.id)).group_by(SapIsuSyncJob.status)).all()
    counts = {s.value: 0 for s in SapIsuSyncStatus}
    for status, count in rows:
        counts[status.value if hasattr(status, "value") else str(status)] = int(count)
    last_success = db.execute(
        select(func.max(SapIsuSyncJob.completed_at)).where(SapIsuSyncJob.status == SapIsuSyncStatus.success)
    ).scalar_one_or_none()
    last_problem = db.execute(
        select(SapIsuSyncJob)
        .where(SapIsuSyncJob.status.in_([SapIsuSyncStatus.failed, SapIsuSyncStatus.dead]))
        .order_by(SapIsuSyncJob.updated_at.desc(), SapIsuSyncJob.id.desc())
        .limit(1)
    ).scalar_one_or_none()
    link_count = int(db.execute(select(func.count(SapIsuObjectLink.id))).scalar_one())
    return {
        "counts": counts,
        "last_successful_sync_at": last_success,
        "last_error": last_problem.last_error if last_problem else None,
        "link_count": link_count,
    }
