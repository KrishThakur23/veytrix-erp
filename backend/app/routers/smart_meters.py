from __future__ import annotations

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload

from app.database import get_db
from app.models import ElectricityConnection, SmartMeterTelemetry, User, UserRole
from app.schemas import (
    ConsumptionBucketOut,
    MeterReadingOut,
    MissingTelemetryOut,
    TelemetryBatchRequest,
    TelemetryIngestItem,
    TelemetryOut,
    TelemetryRollupRequest,
    TelemetrySimulateRequest,
)
from app.services.audit import record_audit
from app.services.auth import EMPLOYEE_READ_ROLES, ensure_customer_access, require_roles
from app.services.queries import serialize_reading, serialize_telemetry
from app.services.smart_meter_service import (
    detect_missing_telemetry,
    get_consumption_series,
    ingest_telemetry_items,
    rollup_telemetry_to_monthly_reading,
    simulate_smart_meter_readings,
)

router = APIRouter(prefix="/api/v1/smart-meters", tags=["Smart Meters & Telemetry"])


@router.get("/telemetry", response_model=list[TelemetryOut])
def list_recent_telemetry(
    meter_id: int | None = Query(default=None),
    connection_id: int | None = Query(default=None),
    limit: int = Query(default=60, ge=1, le=500),
    db: Session = Depends(get_db),
    actor: User = Depends(require_roles(*EMPLOYEE_READ_ROLES, UserRole.customer)),
) -> list[TelemetryOut]:
    filters = []
    if meter_id is not None:
        filters.append(SmartMeterTelemetry.meter_id == meter_id)
    if connection_id is not None:
        filters.append(SmartMeterTelemetry.connection_id == connection_id)

    stmt = select(SmartMeterTelemetry).join(
        ElectricityConnection, SmartMeterTelemetry.connection_id == ElectricityConnection.id
    )
    if actor.role == UserRole.customer:
        filters.append(ElectricityConnection.customer_id == actor.customer_id)

    rows = list(
        db.execute(
            stmt.options(joinedload(SmartMeterTelemetry.meter))
            .where(*filters)
            .order_by(SmartMeterTelemetry.recorded_at.desc())
            .limit(limit)
        ).scalars()
    )
    return [serialize_telemetry(r) for r in rows]


@router.post("/ingest", response_model=TelemetryOut, status_code=status.HTTP_201_CREATED)
def ingest_single_telemetry(
    payload: TelemetryIngestItem,
    db: Session = Depends(get_db),
    actor: User = Depends(
        require_roles(UserRole.admin, UserRole.field_technician, UserRole.billing_officer)
    ),
) -> TelemetryOut:
    inserted, gaps = ingest_telemetry_items(db, [payload])
    if inserted:
        record_audit(
            db,
            actor=actor,
            action="smart_meter.ingested",
            entity_type="smart_meter_telemetry",
            entity_id=inserted[0].id,
            entity_ref=payload.meter_serial,
            summary=f"Ingested telemetry for {payload.meter_serial} ({inserted[0].interval_kwh} kWh, gaps={gaps})",
        )
    db.commit()
    if not inserted:
        existing = db.execute(
            select(SmartMeterTelemetry)
            .options(joinedload(SmartMeterTelemetry.meter))
            .order_by(SmartMeterTelemetry.id.desc())
            .limit(1)
        ).scalar_one()
        return serialize_telemetry(existing)
    loaded = db.execute(
        select(SmartMeterTelemetry)
        .options(joinedload(SmartMeterTelemetry.meter))
        .where(SmartMeterTelemetry.id == inserted[0].id)
    ).scalar_one()
    return serialize_telemetry(loaded)


@router.post("/ingest-batch", status_code=status.HTTP_201_CREATED)
def ingest_batch_telemetry(
    payload: TelemetryBatchRequest,
    db: Session = Depends(get_db),
    actor: User = Depends(
        require_roles(UserRole.admin, UserRole.field_technician, UserRole.billing_officer)
    ),
) -> dict[str, int]:
    inserted, gaps = ingest_telemetry_items(db, payload.readings)
    record_audit(
        db,
        actor=actor,
        action="smart_meter.batch_ingested",
        entity_type="smart_meter_telemetry",
        summary=f"Batch ingested {len(inserted)} smart meter telemetry intervals (gaps={gaps})",
        after_state={"inserted": len(inserted), "gaps_detected": gaps},
    )
    db.commit()
    return {"inserted_count": len(inserted), "gaps_detected": gaps}


@router.post("/simulate")
def simulate_telemetry(
    payload: TelemetrySimulateRequest,
    db: Session = Depends(get_db),
    actor: User = Depends(require_roles(UserRole.admin, UserRole.field_technician)),
) -> dict[str, int]:
    inserted, gaps = simulate_smart_meter_readings(
        db,
        hours=payload.hours,
        meter_id=payload.meter_id,
        inject_drop_anomaly=payload.inject_drop_anomaly,
    )
    record_audit(
        db,
        actor=actor,
        action="smart_meter.simulated",
        entity_type="smart_meter_telemetry",
        summary=(
            f"Simulated {len(inserted)} smart meter readings ({payload.hours}h, "
            f"inject_drop_anomaly={payload.inject_drop_anomaly})"
        ),
    )
    db.commit()
    return {"inserted_count": len(inserted), "gaps_detected": gaps}


@router.post("/rollup-monthly", response_model=list[MeterReadingOut])
def rollup_monthly(
    payload: TelemetryRollupRequest,
    db: Session = Depends(get_db),
    actor: User = Depends(
        require_roles(UserRole.admin, UserRole.field_technician, UserRole.billing_officer)
    ),
) -> list[MeterReadingOut]:
    readings = rollup_telemetry_to_monthly_reading(
        db, payload.billing_period, meter_id=payload.meter_id
    )
    if readings:
        record_audit(
            db,
            actor=actor,
            action="smart_meter.rolled_up",
            entity_type="meter_reading",
            summary=f"Rolled up {len(readings)} smart meter monthly readings for {payload.billing_period}",
        )
    db.commit()
    if not readings:
        return []
    loaded = list(
        db.execute(
            select(type(readings[0]))
            .options(
                joinedload(type(readings[0]).meter),
                joinedload(type(readings[0]).connection).joinedload(ElectricityConnection.customer),
            )
            .where(type(readings[0]).id.in_([r.id for r in readings]))
        ).scalars()
    )
    return [serialize_reading(r) for r in loaded]


@router.get("/consumption-series", response_model=list[ConsumptionBucketOut])
def consumption_series(
    granularity: str = Query(default="daily", pattern="^(hourly|daily|monthly)$"),
    connection_id: int | None = Query(default=None),
    meter_id: int | None = Query(default=None),
    customer_id: int | None = Query(default=None),
    db: Session = Depends(get_db),
    actor: User = Depends(require_roles(*EMPLOYEE_READ_ROLES, UserRole.customer)),
) -> list[ConsumptionBucketOut]:
    effective_customer_id = customer_id
    if actor.role == UserRole.customer:
        if customer_id is not None:
            ensure_customer_access(actor, customer_id)
        effective_customer_id = actor.customer_id
    return get_consumption_series(
        db,
        granularity=granularity,
        connection_id=connection_id,
        meter_id=meter_id,
        customer_id=effective_customer_id,
    )


@router.get("/missing-readings", response_model=list[MissingTelemetryOut])
def missing_readings(
    stale_hours: int = Query(default=6, ge=1, le=720),
    db: Session = Depends(get_db),
    _actor: User = Depends(require_roles(*EMPLOYEE_READ_ROLES)),
) -> list[MissingTelemetryOut]:
    return detect_missing_telemetry(db, stale_hours=stale_hours)
