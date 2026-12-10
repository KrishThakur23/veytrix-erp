from __future__ import annotations

import math

from fastapi import APIRouter, Depends, Query
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.database import get_db
from app.models import AuditLog, User, UserRole
from app.schemas import AuditLogOut, PaginatedResponse
from app.services.auth import require_roles

router = APIRouter(prefix="/api/v1/audit-logs", tags=["Audit Trail"])


@router.get("", response_model=PaginatedResponse[AuditLogOut])
def list_audit_logs(
    q: str | None = Query(default=None),
    entity_type: str | None = Query(default=None),
    entity_id: int | None = Query(default=None),
    customer_id: int | None = Query(default=None),
    actor_role: str | None = Query(default=None),
    action: str | None = Query(default=None),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=25, ge=1, le=200),
    db: Session = Depends(get_db),
    _actor: User = Depends(require_roles(UserRole.admin, UserRole.auditor, UserRole.billing_officer)),
) -> PaginatedResponse[AuditLogOut]:
    filters = []
    if entity_type:
        filters.append(AuditLog.entity_type == entity_type)
    if entity_id is not None:
        filters.append(AuditLog.entity_id == entity_id)
    if customer_id is not None:
        filters.append(AuditLog.customer_id == customer_id)
    if actor_role:
        filters.append(AuditLog.actor_role == actor_role)
    if action:
        filters.append(AuditLog.action.ilike(f"%{action.strip()}%"))
    if q and q.strip():
        pattern = f"%{q.strip()}%"
        filters.append(
            or_(
                AuditLog.actor_email.ilike(pattern),
                AuditLog.action.ilike(pattern),
                AuditLog.entity_ref.ilike(pattern),
                AuditLog.summary.ilike(pattern),
            )
        )

    total = int(db.execute(select(func.count(AuditLog.id)).where(*filters)).scalar_one())
    total_pages = max(1, math.ceil(total / page_size))

    rows = list(
        db.execute(
            select(AuditLog)
            .where(*filters)
            .order_by(AuditLog.created_at.desc(), AuditLog.id.desc())
            .offset((page - 1) * page_size)
            .limit(page_size)
        ).scalars()
    )

    return PaginatedResponse(
        items=[AuditLogOut.model_validate(r) for r in rows],
        total=total,
        page=page,
        page_size=page_size,
        total_pages=total_pages,
    )
