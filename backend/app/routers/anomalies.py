from __future__ import annotations

from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload

from app.database import get_db
from app.models import (
    AnomalyAlert,
    AnomalySeverity,
    AnomalyStatus,
    ElectricityConnection,
    FieldWorkOrder,
    User,
    UserRole,
    WorkOrderPriority,
    WorkOrderStatus,
    WorkOrderType,
)
from app.schemas import (
    AnomalyAlertOut,
    AnomalyScanResponse,
    AnomalyUpdateRequest,
    WorkOrderOut,
)
from app.services.anomaly_detector import run_anomaly_detection_scan
from app.services.audit import record_audit
from app.services.auth import EMPLOYEE_READ_ROLES, require_roles
from app.services.codes import generate_next_code
from app.services.events_bus import event_bus
from app.services.metrics import open_anomalies_gauge
from app.services.queries import serialize_anomaly, serialize_work_order

router = APIRouter(prefix="/api/v1/anomalies", tags=["AI Anomaly Detection"])


def _load_anomaly(db: Session, alert_id: int) -> AnomalyAlert:
    alert = db.execute(
        select(AnomalyAlert)
        .options(
            joinedload(AnomalyAlert.connection).joinedload(ElectricityConnection.customer),
            joinedload(AnomalyAlert.meter),
        )
        .where(AnomalyAlert.id == alert_id)
    ).scalar_one_or_none()
    if not alert:
        raise HTTPException(status_code=404, detail="Anomaly alert not found.")
    return alert


@router.get("", response_model=list[AnomalyAlertOut])
def list_anomalies(
    alert_status: AnomalyStatus | None = Query(default=None, alias="status"),
    severity: AnomalySeverity | None = Query(default=None),
    connection_id: int | None = Query(default=None),
    db: Session = Depends(get_db),
    _actor: User = Depends(require_roles(*EMPLOYEE_READ_ROLES)),
) -> list[AnomalyAlertOut]:
    filters = []
    if alert_status is not None:
        filters.append(AnomalyAlert.status == alert_status)
    if severity is not None:
        filters.append(AnomalyAlert.severity == severity)
    if connection_id is not None:
        filters.append(AnomalyAlert.connection_id == connection_id)

    rows = list(
        db.execute(
            select(AnomalyAlert)
            .options(
                joinedload(AnomalyAlert.connection).joinedload(ElectricityConnection.customer),
                joinedload(AnomalyAlert.meter),
            )
            .where(*filters)
            .order_by(AnomalyAlert.detected_at.desc(), AnomalyAlert.id.desc())
        ).scalars()
    )
    return [serialize_anomaly(r) for r in rows]


@router.post("/scan", response_model=AnomalyScanResponse)
def run_scan(
    db: Session = Depends(get_db),
    actor: User = Depends(
        require_roles(UserRole.admin, UserRole.billing_officer, UserRole.field_technician)
    ),
) -> AnomalyScanResponse:
    scanned, new_alerts, total_open = run_anomaly_detection_scan(db)
    record_audit(
        db,
        actor=actor,
        action="anomaly.scan_executed",
        entity_type="anomaly_alert",
        summary=f"Executed ML Isolation Forest scan across {scanned} active connections ({new_alerts} new alerts)",
        after_state={"scanned": scanned, "new_alerts": new_alerts, "total_open": total_open},
    )
    db.commit()
    return AnomalyScanResponse(
        scanned_connections=scanned,
        new_alerts_created=new_alerts,
        total_open_alerts=total_open,
    )


@router.patch("/{alert_id}", response_model=AnomalyAlertOut)
def update_anomaly_status(
    alert_id: int,
    payload: AnomalyUpdateRequest,
    db: Session = Depends(get_db),
    actor: User = Depends(
        require_roles(UserRole.admin, UserRole.billing_officer, UserRole.field_technician)
    ),
) -> AnomalyAlertOut:
    alert = _load_anomaly(db, alert_id)
    prev_status = alert.status.value
    alert.status = payload.status
    alert.reviewed_by_user_id = actor.id
    if payload.resolution_notes is not None:
        alert.resolution_notes = payload.resolution_notes
    if payload.status in (
        AnomalyStatus.confirmed_issue,
        AnomalyStatus.false_positive,
        AnomalyStatus.resolved,
    ):
        alert.resolved_at = datetime.now(timezone.utc)

    record_audit(
        db,
        actor=actor,
        action="anomaly.reviewed",
        entity_type="anomaly_alert",
        entity_id=alert.id,
        customer_id=alert.connection.customer_id if alert.connection else None,
        summary=f"Updated anomaly #{alert.id} status: {prev_status} -> {payload.status.value}",
        before_state={"status": prev_status},
        after_state={"status": payload.status.value, "notes": payload.resolution_notes},
    )
    db.commit()

    open_count = int(
        len(
            db.execute(
                select(AnomalyAlert.id).where(
                    AnomalyAlert.status.in_([AnomalyStatus.open, AnomalyStatus.investigating])
                )
            ).scalars().all()
        )
    )
    open_anomalies_gauge.set(open_count)
    return serialize_anomaly(_load_anomaly(db, alert.id))


@router.post("/{alert_id}/create-work-order", response_model=WorkOrderOut, status_code=status.HTTP_201_CREATED)
def create_work_order_from_anomaly(
    alert_id: int,
    technician_id: int | None = Query(default=None),
    db: Session = Depends(get_db),
    actor: User = Depends(
        require_roles(UserRole.admin, UserRole.billing_officer, UserRole.field_technician)
    ),
) -> WorkOrderOut:
    alert = _load_anomaly(db, alert_id)
    if alert.linked_work_order_id is not None:
        raise HTTPException(
            status_code=409,
            detail=f"Anomaly #{alert.id} already has linked work order #{alert.linked_work_order_id}.",
        )

    conn = alert.connection
    prefix = f"WO-{datetime.now(timezone.utc).strftime('%Y%m')}"
    wo_num = generate_next_code(db, FieldWorkOrder.work_order_number, prefix=prefix)

    wo_status = WorkOrderStatus.assigned if technician_id else WorkOrderStatus.open
    priority = (
        WorkOrderPriority.urgent
        if alert.severity == AnomalySeverity.critical
        else WorkOrderPriority.high
    )

    wo = FieldWorkOrder(
        work_order_number=wo_num,
        customer_id=conn.customer_id,
        connection_id=conn.id,
        meter_id=alert.meter_id,
        assigned_technician_id=technician_id,
        request_type=WorkOrderType.anomaly_inspection,
        priority=priority,
        status=wo_status,
        title=f"Investigate Consumption Anomaly ({conn.account_number})",
        description=alert.summary,
        source="anomaly_alert",
        created_by_user_id=actor.id,
    )
    db.add(wo)
    db.flush()

    alert.linked_work_order_id = wo.id
    alert.status = AnomalyStatus.investigating
    record_audit(
        db,
        actor=actor,
        action="work_order.created_from_anomaly",
        entity_type="field_work_order",
        entity_id=wo.id,
        entity_ref=wo.work_order_number,
        customer_id=wo.customer_id,
        summary=f"Created field inspection {wo.work_order_number} from anomaly alert #{alert.id}",
    )
    db.commit()

    event_bus.publish(
        "work_order_updated",
        {"work_order_number": wo.work_order_number, "status": wo.status.value},
    )
    loaded = db.execute(
        select(FieldWorkOrder)
        .options(
            joinedload(FieldWorkOrder.customer),
            joinedload(FieldWorkOrder.connection),
            joinedload(FieldWorkOrder.meter),
            joinedload(FieldWorkOrder.assigned_technician),
        )
        .where(FieldWorkOrder.id == wo.id)
    ).scalar_one()
    return serialize_work_order(loaded)
