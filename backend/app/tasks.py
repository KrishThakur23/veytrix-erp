from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal
from typing import Callable

from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload, selectinload

from app.celery_app import celery_app
from app.database import SessionLocal
from app.models import (
    Bill,
    BillStatus,
    BillingJob,
    BillingJobStatus,
    ElectricityConnection,
    MeterReading,
    TariffPlan,
)
from app.services.billing_engine import _build_bill_for_reading, money
from app.services.codes import format_code, next_code_sequence
from app.services.events_bus import event_bus
from app.services.metrics import bills_generated_total


def execute_billing_job_sync(
    job_id: int,
    *,
    reading_ids: list[int] | None = None,
    session_factory: Callable[[], Session] = SessionLocal,
) -> None:
    """Process an asynchronous billing cycle job in batches and broadcast SSE progress."""
    db = session_factory()
    try:
        job = db.get(BillingJob, job_id)
        if not job:
            return

        job.status = BillingJobStatus.running
        job.started_at = datetime.now(timezone.utc)
        db.commit()

        filters = [
            MeterReading.billing_period == job.billing_period,
            MeterReading.is_billed.is_(False),
        ]
        if reading_ids is not None:
            filters.append(MeterReading.id.in_(reading_ids))

        unbilled_ids = list(
            db.execute(
                select(MeterReading.id).where(*filters).order_by(MeterReading.id.asc())
            ).scalars()
        )
        job.total_items = len(unbilled_ids)
        job.processed_items = 0
        job.succeeded_items = 0
        job.failed_items = 0
        job.failed_reading_ids = []
        job.error_summary = []
        db.commit()

        event_bus.publish(
            "billing_job_progress",
            {
                "job_id": job.id,
                "job_code": job.job_code,
                "status": job.status.value,
                "total_items": job.total_items,
                "processed_items": 0,
                "succeeded_items": 0,
                "failed_items": 0,
            },
        )

        if not unbilled_ids:
            job.status = BillingJobStatus.completed
            job.completed_at = datetime.now(timezone.utc)
            db.commit()
            event_bus.publish(
                "billing_job_progress",
                {
                    "job_id": job.id,
                    "job_code": job.job_code,
                    "status": job.status.value,
                    "total_items": 0,
                    "processed_items": 0,
                    "succeeded_items": 0,
                    "failed_items": 0,
                    "total_billed_amount": "0.00",
                },
            )
            return

        billed_conn_ids = set(
            db.execute(
                select(Bill.connection_id).where(
                    Bill.billing_period == job.billing_period,
                    Bill.status != BillStatus.void,
                )
            ).scalars()
        )

        period_compact = job.billing_period.replace("-", "")
        prefix = f"INV-{period_compact}"
        seq = next_code_sequence(db, Bill.invoice_number, prefix=prefix)

        batch_size = 250
        running_total = money(job.total_billed_amount)
        failed_ids: list[int] = []
        errors: list[str] = []

        for idx in range(0, len(unbilled_ids), batch_size):
            chunk_ids = unbilled_ids[idx : idx + batch_size]
            readings = list(
                db.execute(
                    select(MeterReading)
                    .options(
                        joinedload(MeterReading.connection).joinedload(ElectricityConnection.customer),
                        joinedload(MeterReading.connection)
                        .joinedload(ElectricityConnection.tariff_plan)
                        .selectinload(TariffPlan.slabs),
                    )
                    .where(MeterReading.id.in_(chunk_ids))
                    .order_by(MeterReading.id.asc())
                ).scalars()
            )
            batch_bills: list[Bill] = []
            for reading in readings:
                job.processed_items += 1
                conn = reading.connection
                if not conn:
                    job.failed_items += 1
                    failed_ids.append(reading.id)
                    errors.append(f"Reading #{reading.id}: Missing connection.")
                    continue
                if conn.id in billed_conn_ids:
                    job.failed_items += 1
                    failed_ids.append(reading.id)
                    errors.append(
                        f"Reading #{reading.id}: Connection {conn.account_number} already billed for {job.billing_period}."
                    )
                    continue
                try:
                    bill = _build_bill_for_reading(
                        reading,
                        conn,
                        invoice_number=format_code(prefix, seq),
                    )
                    batch_bills.append(bill)
                    billed_conn_ids.add(conn.id)
                    seq += 1
                    job.succeeded_items += 1
                    running_total = (running_total + money(bill.total_amount)).quantize(Decimal("0.01"))
                    bills_generated_total.labels(mode="async_job").inc()
                except Exception as exc:  # pragma: no cover - defensive guard
                    job.failed_items += 1
                    failed_ids.append(reading.id)
                    errors.append(f"Reading #{reading.id}: {exc}")

            if batch_bills:
                db.add_all(batch_bills)
            job.total_billed_amount = running_total
            job.failed_reading_ids = failed_ids
            job.error_summary = errors[:50]
            db.commit()

            event_bus.publish(
                "billing_job_progress",
                {
                    "job_id": job.id,
                    "job_code": job.job_code,
                    "status": job.status.value,
                    "total_items": job.total_items,
                    "processed_items": job.processed_items,
                    "succeeded_items": job.succeeded_items,
                    "failed_items": job.failed_items,
                    "total_billed_amount": str(job.total_billed_amount),
                },
            )

        job.status = (
            BillingJobStatus.completed_with_errors
            if job.failed_items > 0
            else BillingJobStatus.completed
        )
        job.completed_at = datetime.now(timezone.utc)
        db.commit()

        event_bus.publish(
            "billing_job_progress",
            {
                "job_id": job.id,
                "job_code": job.job_code,
                "status": job.status.value,
                "total_items": job.total_items,
                "processed_items": job.processed_items,
                "succeeded_items": job.succeeded_items,
                "failed_items": job.failed_items,
                "total_billed_amount": str(job.total_billed_amount),
            },
        )
    except Exception as exc:  # pragma: no cover
        db.rollback()
        failed_job = db.get(BillingJob, job_id)
        if failed_job:
            failed_job.status = BillingJobStatus.failed
            failed_job.error_summary = [str(exc)]
            failed_job.completed_at = datetime.now(timezone.utc)
            db.commit()
    finally:
        db.close()


@celery_app.task(name="veytrix.run_billing_job")
def celery_run_billing_job(job_id: int, reading_ids: list[int] | None = None) -> None:
    execute_billing_job_sync(job_id, reading_ids=reading_ids)


@celery_app.task(name="veytrix.process_sap_isu_outbox")
def celery_process_sap_isu_outbox(limit: int = 100) -> dict:
    """Push due SAP IS-U sync jobs. Schedule it (e.g. Celery beat every minute) once
    SAP_ISU_ENABLED=true; it does nothing while the integration is disabled."""
    from app.config import get_settings
    from app.services.sap_isu.service import process_outbox

    if not get_settings().sap_isu_enabled:
        return {"processed": 0, "skipped": "SAP_ISU_ENABLED is false"}
    db = SessionLocal()
    try:
        result = process_outbox(db, limit=limit)
        db.commit()
        return result
    finally:
        db.close()
