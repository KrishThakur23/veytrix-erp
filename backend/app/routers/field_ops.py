from __future__ import annotations

import re
import uuid
from datetime import datetime, timezone
from pathlib import Path

from fastapi import APIRouter, Depends, File, HTTPException, Query, UploadFile, status
from fastapi.responses import FileResponse
from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload

from app.config import get_settings
from app.database import get_db
from app.models import (
    Customer,
    ElectricityConnection,
    FieldWorkOrder,
    Meter,
    User,
    UserRole,
    WorkOrderPriority,
    WorkOrderStatus,
)
from app.schemas import WorkOrderCreate, WorkOrderOut, WorkOrderUpdate
from app.services.audit import record_audit
from app.services.auth import EMPLOYEE_READ_ROLES, ensure_customer_access, require_roles
from app.services.codes import generate_next_code
from app.services.events_bus import event_bus
from app.services.queries import serialize_work_order

router = APIRouter(prefix="/api/v1/field-ops", tags=["Field Operations & Service Requests"])

UPLOAD_URL_PREFIX = "/api/v1/field-ops/uploads/"
_UPLOAD_NAME_RE = re.compile(r"^wo_(\d+)_[0-9a-f]{12}\.(png|jpg|jpeg|webp|gif)$")

# Extension -> accepted leading "magic" bytes. The extension alone is attacker controlled,
# so the file content must match an image signature as well.
IMAGE_SIGNATURES: dict[str, tuple[bytes, ...]] = {
    ".png": (b"\x89PNG\r\n\x1a\n",),
    ".jpg": (b"\xff\xd8\xff",),
    ".jpeg": (b"\xff\xd8\xff",),
    ".gif": (b"GIF87a", b"GIF89a"),
    ".webp": (b"RIFF",),
}
ALLOWED_IMAGE_EXTS = set(IMAGE_SIGNATURES)
_MEDIA_TYPES = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".gif": "image/gif",
    ".webp": "image/webp",
}


def _looks_like_image(ext: str, head: bytes) -> bool:
    if not any(head.startswith(sig) for sig in IMAGE_SIGNATURES[ext]):
        return False
    if ext == ".webp":
        return head[8:12] == b"WEBP"
    return True


def _load_wo(db: Session, wo_id: int) -> FieldWorkOrder:
    wo = db.execute(
        select(FieldWorkOrder)
        .options(
            joinedload(FieldWorkOrder.customer),
            joinedload(FieldWorkOrder.connection),
            joinedload(FieldWorkOrder.meter),
            joinedload(FieldWorkOrder.assigned_technician),
        )
        .where(FieldWorkOrder.id == wo_id)
    ).scalar_one_or_none()
    if not wo:
        raise HTTPException(status_code=404, detail="Field work order not found.")
    return wo


@router.get("/work-orders", response_model=list[WorkOrderOut])
def list_work_orders(
    wo_status: WorkOrderStatus | None = Query(default=None, alias="status"),
    priority: WorkOrderPriority | None = Query(default=None),
    assigned_technician_id: int | None = Query(default=None),
    customer_id: int | None = Query(default=None),
    db: Session = Depends(get_db),
    actor: User = Depends(require_roles(*EMPLOYEE_READ_ROLES, UserRole.customer)),
) -> list[WorkOrderOut]:
    filters = []
    if wo_status is not None:
        filters.append(FieldWorkOrder.status == wo_status)
    if priority is not None:
        filters.append(FieldWorkOrder.priority == priority)
    if assigned_technician_id is not None:
        filters.append(FieldWorkOrder.assigned_technician_id == assigned_technician_id)
    if actor.role == UserRole.customer:
        if customer_id is not None:
            ensure_customer_access(actor, customer_id)
        filters.append(FieldWorkOrder.customer_id == actor.customer_id)
    elif customer_id is not None:
        filters.append(FieldWorkOrder.customer_id == customer_id)

    rows = list(
        db.execute(
            select(FieldWorkOrder)
            .options(
                joinedload(FieldWorkOrder.customer),
                joinedload(FieldWorkOrder.connection),
                joinedload(FieldWorkOrder.meter),
                joinedload(FieldWorkOrder.assigned_technician),
            )
            .where(*filters)
            .order_by(FieldWorkOrder.created_at.desc(), FieldWorkOrder.id.desc())
        ).scalars()
    )
    return [serialize_work_order(r) for r in rows]


@router.post("/work-orders", response_model=WorkOrderOut, status_code=status.HTTP_201_CREATED)
def create_work_order(
    payload: WorkOrderCreate,
    db: Session = Depends(get_db),
    actor: User = Depends(
        require_roles(
            UserRole.admin,
            UserRole.billing_officer,
            UserRole.field_technician,
            UserRole.customer,
        )
    ),
) -> WorkOrderOut:
    target_customer_id = payload.customer_id
    if actor.role == UserRole.customer:
        ensure_customer_access(actor, target_customer_id)

    customer = db.get(Customer, target_customer_id)
    if not customer:
        raise HTTPException(status_code=404, detail="Customer not found.")

    if payload.connection_id is not None:
        conn = db.get(ElectricityConnection, payload.connection_id)
        if not conn or conn.customer_id != customer.id:
            raise HTTPException(status_code=404, detail="Connection not found for customer.")

    if payload.meter_id is not None:
        meter = db.get(Meter, payload.meter_id)
        meter_conn = db.get(ElectricityConnection, meter.connection_id) if meter and meter.connection_id else None
        if not meter_conn or meter_conn.customer_id != customer.id:
            raise HTTPException(status_code=404, detail="Meter not found for customer.")
        if payload.connection_id is not None and meter.connection_id != payload.connection_id:
            raise HTTPException(status_code=422, detail="Meter is not installed on the given connection.")

    tech_id = payload.assigned_technician_id if actor.role != UserRole.customer else None
    if tech_id is not None:
        tech = db.get(User, tech_id)
        if not tech or tech.role != UserRole.field_technician:
            raise HTTPException(status_code=422, detail="Assigned user must have role field_technician.")

    prefix = f"WO-{datetime.now(timezone.utc).strftime('%Y%m')}"
    wo_num = generate_next_code(db, FieldWorkOrder.work_order_number, prefix=prefix)
    wo = FieldWorkOrder(
        work_order_number=wo_num,
        customer_id=customer.id,
        connection_id=payload.connection_id,
        meter_id=payload.meter_id,
        assigned_technician_id=tech_id,
        request_type=payload.request_type,
        priority=payload.priority,
        status=WorkOrderStatus.assigned if tech_id else WorkOrderStatus.open,
        title=payload.title.strip(),
        description=payload.description.strip(),
        source="customer_portal" if actor.role == UserRole.customer else actor.role.value,
        scheduled_for=payload.scheduled_for,
        created_by_user_id=actor.id,
    )
    db.add(wo)
    db.flush()

    record_audit(
        db,
        actor=actor,
        action="work_order.created",
        entity_type="field_work_order",
        entity_id=wo.id,
        entity_ref=wo.work_order_number,
        customer_id=customer.id,
        summary=f"Created service request / work order {wo.work_order_number}: {wo.title}",
        after_state={"status": wo.status.value, "priority": wo.priority.value, "type": wo.request_type.value},
    )
    db.commit()

    event_bus.publish(
        "work_order_updated",
        {
            "work_order_number": wo.work_order_number,
            "status": wo.status.value,
            "customer_id": wo.customer_id,
        },
    )
    return serialize_work_order(_load_wo(db, wo.id))


@router.patch("/work-orders/{wo_id}", response_model=WorkOrderOut)
def update_work_order(
    wo_id: int,
    payload: WorkOrderUpdate,
    db: Session = Depends(get_db),
    actor: User = Depends(
        require_roles(UserRole.admin, UserRole.field_technician, UserRole.billing_officer)
    ),
) -> WorkOrderOut:
    wo = _load_wo(db, wo_id)
    if (
        actor.role == UserRole.field_technician
        and wo.assigned_technician_id is not None
        and wo.assigned_technician_id != actor.id
    ):
        raise HTTPException(
            status_code=403,
            detail="Field technicians can only update work orders assigned to them.",
        )
    before = {
        "status": wo.status.value,
        "assigned_technician_id": wo.assigned_technician_id,
        "priority": wo.priority.value,
    }
    now = datetime.now(timezone.utc)

    if payload.assigned_technician_id is not None:
        tech = db.get(User, payload.assigned_technician_id)
        if not tech or tech.role != UserRole.field_technician:
            raise HTTPException(status_code=422, detail="Assigned user must have role field_technician.")
        wo.assigned_technician_id = tech.id
        if wo.status == WorkOrderStatus.open and payload.status is None:
            wo.status = WorkOrderStatus.assigned

    if payload.priority is not None:
        wo.priority = payload.priority
    if payload.inspection_notes is not None:
        wo.inspection_notes = payload.inspection_notes
    if payload.photo_urls is not None:
        # Photos are added through the upload endpoint; PATCH may only remove existing ones.
        # Accepting arbitrary strings here would let anyone plant external links that
        # staff then open from the console.
        existing = list(wo.photo_urls or [])
        unknown = [u for u in payload.photo_urls if u not in existing]
        if unknown:
            raise HTTPException(
                status_code=422,
                detail="photo_urls may only keep or remove photos uploaded to this work order.",
            )
        wo.photo_urls = payload.photo_urls
    if payload.scheduled_for is not None:
        wo.scheduled_for = payload.scheduled_for
    if payload.status is not None:
        wo.status = payload.status
        if payload.status == WorkOrderStatus.in_progress and wo.started_at is None:
            wo.started_at = now
        elif payload.status == WorkOrderStatus.completed:
            wo.started_at = wo.started_at or now
            wo.completed_at = now

    record_audit(
        db,
        actor=actor,
        action="work_order.updated",
        entity_type="field_work_order",
        entity_id=wo.id,
        entity_ref=wo.work_order_number,
        customer_id=wo.customer_id,
        summary=f"Updated work order {wo.work_order_number} -> {wo.status.value}",
        before_state=before,
        after_state={
            "status": wo.status.value,
            "assigned_technician_id": wo.assigned_technician_id,
            "priority": wo.priority.value,
            "inspection_notes": wo.inspection_notes,
        },
    )
    db.commit()

    event_bus.publish(
        "work_order_updated",
        {
            "work_order_number": wo.work_order_number,
            "status": wo.status.value,
            "customer_id": wo.customer_id,
        },
    )
    return serialize_work_order(_load_wo(db, wo.id))


@router.post("/work-orders/{wo_id}/photos", response_model=WorkOrderOut)
async def upload_inspection_photo(
    wo_id: int,
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
    actor: User = Depends(require_roles(UserRole.admin, UserRole.field_technician)),
) -> WorkOrderOut:
    wo = _load_wo(db, wo_id)
    if (
        actor.role == UserRole.field_technician
        and wo.assigned_technician_id is not None
        and wo.assigned_technician_id != actor.id
    ):
        raise HTTPException(
            status_code=403,
            detail="Field technicians can only add photos to work orders assigned to them.",
        )
    ext = Path(file.filename or "evidence.png").suffix.lower()
    if ext not in ALLOWED_IMAGE_EXTS:
        raise HTTPException(
            status_code=422,
            detail=f"Unsupported file extension '{ext}'. Allowed: {', '.join(sorted(ALLOWED_IMAGE_EXTS))}",
        )

    settings = get_settings()
    # Read at most limit+1 bytes so an oversized upload is rejected without buffering it all.
    content = await file.read(settings.max_upload_bytes + 1)
    if len(content) > settings.max_upload_bytes:
        raise HTTPException(
            status_code=413,
            detail=f"Uploaded photo exceeds {settings.max_upload_bytes // (1024 * 1024)} MB limit.",
        )
    if not _looks_like_image(ext, content[:16]):
        raise HTTPException(status_code=422, detail="Uploaded file is not a valid image of that type.")

    uploads_root = Path(settings.uploads_dir).resolve()
    uploads_root.mkdir(parents=True, exist_ok=True)
    safe_name = f"wo_{wo.id}_{uuid.uuid4().hex[:12]}{ext}"
    target_path = (uploads_root / safe_name).resolve()
    if target_path.parent != uploads_root:
        raise HTTPException(status_code=400, detail="Invalid upload path.")
    target_path.write_bytes(content)

    photos = list(wo.photo_urls or [])
    photos.append(f"{UPLOAD_URL_PREFIX}{safe_name}")
    wo.photo_urls = photos

    record_audit(
        db,
        actor=actor,
        action="work_order.photo_uploaded",
        entity_type="field_work_order",
        entity_id=wo.id,
        entity_ref=wo.work_order_number,
        customer_id=wo.customer_id,
        summary=f"Uploaded field inspection attachment {safe_name} to {wo.work_order_number}",
    )
    db.commit()
    return serialize_work_order(_load_wo(db, wo.id))


@router.get("/uploads/{filename}")
def get_uploaded_photo(
    filename: str,
    db: Session = Depends(get_db),
    actor: User = Depends(require_roles(*EMPLOYEE_READ_ROLES, UserRole.customer)),
) -> FileResponse:
    # Inspection photos can show customers' homes and meters, so they require a login,
    # and customers may only open photos from their own work orders.
    match = _UPLOAD_NAME_RE.match(filename)
    if not match:
        raise HTTPException(status_code=404, detail="Uploaded file not found.")
    wo = db.get(FieldWorkOrder, int(match.group(1)))
    if wo is None or f"{UPLOAD_URL_PREFIX}{filename}" not in (wo.photo_urls or []):
        raise HTTPException(status_code=404, detail="Uploaded file not found.")
    if actor.role == UserRole.customer:
        ensure_customer_access(actor, wo.customer_id)

    settings = get_settings()
    uploads_root = Path(settings.uploads_dir).resolve()
    target = (uploads_root / filename).resolve()
    if target.parent != uploads_root or not target.is_file():
        raise HTTPException(status_code=404, detail="Uploaded file not found.")
    ext = target.suffix.lower()
    return FileResponse(
        target,
        media_type=_MEDIA_TYPES.get(ext, "application/octet-stream"),
        headers={"X-Content-Type-Options": "nosniff", "Cache-Control": "private, max-age=300"},
    )
