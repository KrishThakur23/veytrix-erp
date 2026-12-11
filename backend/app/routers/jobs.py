from __future__ import annotations

import asyncio
import json

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request, status
from fastapi.responses import StreamingResponse
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.config import get_settings
from app.database import get_db
from app.models import BillingJob, BillingJobStatus, User, UserRole
from app.schemas import BillingJobOut, GenerateBillingCycleRequest
from app.services.audit import record_audit
from app.services.auth import get_current_user_for_stream, require_roles
from app.services.codes import generate_next_code
from app.services.events_bus import event_bus
from app.tasks import celery_run_billing_job, execute_billing_job_sync

router = APIRouter(tags=["Async Jobs & Live Events"])


def _dispatch_job(
    background_tasks: BackgroundTasks,
    db: Session,
    job_id: int,
    reading_ids: list[int] | None = None,
) -> None:
    settings = get_settings()
    bind = db.get_bind()
    session_factory = sessionmaker(bind=bind, autocommit=False, autoflush=False)
    if not settings.celery_always_eager:
        try:
            celery_run_billing_job.delay(job_id, reading_ids)
            return
        except Exception:
            pass
    background_tasks.add_task(
        execute_billing_job_sync,
        job_id,
        reading_ids=reading_ids,
        session_factory=session_factory,
    )


@router.get("/api/v1/jobs", response_model=list[BillingJobOut])
def list_billing_jobs(
    db: Session = Depends(get_db),
    _actor: User = Depends(
        require_roles(
            UserRole.admin,
            UserRole.billing_officer,
            UserRole.auditor,
            UserRole.cashier,
            UserRole.field_technician,
        )
    ),
) -> list[BillingJobOut]:
    rows = list(
        db.execute(select(BillingJob).order_by(BillingJob.created_at.desc()).limit(25)).scalars()
    )
    return [BillingJobOut.model_validate(r) for r in rows]


@router.get("/api/v1/jobs/{job_id}", response_model=BillingJobOut)
def get_billing_job(
    job_id: int,
    db: Session = Depends(get_db),
    _actor: User = Depends(
        require_roles(
            UserRole.admin,
            UserRole.billing_officer,
            UserRole.auditor,
            UserRole.cashier,
            UserRole.field_technician,
        )
    ),
) -> BillingJobOut:
    job = db.get(BillingJob, job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Billing job not found.")
    return BillingJobOut.model_validate(job)


@router.post(
    "/api/v1/jobs/billing-cycle",
    response_model=BillingJobOut,
    status_code=status.HTTP_202_ACCEPTED,
)
def start_async_billing_job(
    payload: GenerateBillingCycleRequest,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
    actor: User = Depends(require_roles(UserRole.admin, UserRole.billing_officer)),
) -> BillingJobOut:
    prefix = f"JOB-{payload.billing_period.replace('-', '')}"
    job_code = generate_next_code(db, BillingJob.job_code, prefix=prefix)
    job = BillingJob(
        job_code=job_code,
        billing_period=payload.billing_period,
        status=BillingJobStatus.queued,
        triggered_by_user_id=actor.id,
    )
    db.add(job)
    db.flush()
    record_audit(
        db,
        actor=actor,
        action="billing_job.started",
        entity_type="billing_job",
        entity_id=job.id,
        entity_ref=job.job_code,
        summary=f"Started async billing cycle job {job.job_code} for {payload.billing_period}",
        after_state={"job_code": job.job_code, "billing_period": payload.billing_period},
    )
    db.commit()
    db.refresh(job)

    _dispatch_job(background_tasks, db, job.id)
    return BillingJobOut.model_validate(job)


@router.post(
    "/api/v1/jobs/{job_id}/retry-failed",
    response_model=BillingJobOut,
    status_code=status.HTTP_202_ACCEPTED,
)
def retry_failed_billing_job(
    job_id: int,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
    actor: User = Depends(require_roles(UserRole.admin, UserRole.billing_officer)),
) -> BillingJobOut:
    prev_job = db.get(BillingJob, job_id)
    if not prev_job:
        raise HTTPException(status_code=404, detail="Billing job not found.")
    if not prev_job.failed_reading_ids:
        raise HTTPException(status_code=409, detail="This billing job has no failed readings to retry.")

    prefix = f"JOB-{prev_job.billing_period.replace('-', '')}"
    job_code = generate_next_code(db, BillingJob.job_code, prefix=prefix)
    retry_job = BillingJob(
        job_code=job_code,
        billing_period=prev_job.billing_period,
        status=BillingJobStatus.queued,
        triggered_by_user_id=actor.id,
    )
    db.add(retry_job)
    db.flush()
    record_audit(
        db,
        actor=actor,
        action="billing_job.retried",
        entity_type="billing_job",
        entity_id=retry_job.id,
        entity_ref=retry_job.job_code,
        summary=f"Retried {len(prev_job.failed_reading_ids)} failed records from {prev_job.job_code}",
    )
    db.commit()
    db.refresh(retry_job)

    _dispatch_job(background_tasks, db, retry_job.id, reading_ids=list(prev_job.failed_reading_ids))
    return BillingJobOut.model_validate(retry_job)


def _visible_to(user: User, raw_message: str) -> bool:
    """Staff see every live event; customers only see events about their own account.

    The bus is shared by all subscribers, so without this filter a logged-in customer would
    receive other customers' payment amounts, receipt numbers and work-order updates.
    """
    if user.role != UserRole.customer:
        return True
    try:
        data = json.loads(raw_message).get("data") or {}
    except (ValueError, AttributeError):
        return False
    return data.get("customer_id") is not None and data.get("customer_id") == user.customer_id


@router.get("/api/v1/events/stream")
async def stream_events(
    request: Request,
    current_user: User = Depends(get_current_user_for_stream),
) -> StreamingResponse:
    sub = event_bus.subscribe()
    _, queue = sub

    async def event_generator():
        try:
            hello = json.dumps({"type": "connected", "user": current_user.email, "role": current_user.role.value})
            yield f"data: {hello}\n\n"
            while True:
                if await request.is_disconnected():
                    break
                try:
                    msg = await asyncio.wait_for(queue.get(), timeout=15.0)
                    if _visible_to(current_user, msg):
                        yield f"data: {msg}\n\n"
                except asyncio.TimeoutError:
                    yield ": keepalive\n\n"
        finally:
            event_bus.unsubscribe(sub)

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
