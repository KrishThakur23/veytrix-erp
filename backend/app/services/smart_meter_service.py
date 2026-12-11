from __future__ import annotations

import math
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, ROUND_HALF_UP

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload

from app.models import (
    ConnectionType,
    ElectricityConnection,
    Meter,
    MeterReading,
    MeterReadingReason,
    MeterStatus,
    MeterType,
    ReadingSource,
    SmartMeterTelemetry,
    TelemetrySource,
)
from app.schemas import ConsumptionBucketOut, MissingTelemetryOut, TelemetryIngestItem
from app.services.metrics import telemetry_ingested_total


def _round_dec(val: Decimal | float, places: str = "0.01") -> Decimal:
    return Decimal(str(val)).quantize(Decimal(places), rounding=ROUND_HALF_UP)


def ingest_telemetry_items(
    db: Session,
    items: list[TelemetryIngestItem],
) -> tuple[list[SmartMeterTelemetry], int]:
    """Validate and ingest timestamped smart meter readings. Returns (inserted_rows, gaps_detected)."""
    serials = {item.meter_serial.strip().upper() for item in items}
    meters = {
        m.meter_serial: m
        for m in db.execute(
            select(Meter).where(Meter.meter_serial.in_(serials))
        ).scalars()
    }

    by_meter: dict[str, list[TelemetryIngestItem]] = defaultdict(list)
    for item in items:
        by_meter[item.meter_serial.strip().upper()].append(item)

    inserted: list[SmartMeterTelemetry] = []
    gaps_count = 0

    for serial, meter_items in by_meter.items():
        meter = meters.get(serial)
        if not meter:
            raise HTTPException(status_code=404, detail=f"Smart meter {serial} not found.")
        if meter.status != MeterStatus.active or meter.connection_id is None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"Meter {serial} must be active and assigned to a connection to ingest telemetry.",
            )

        meter_items.sort(key=lambda x: x.recorded_at)

        prev_row = db.execute(
            select(SmartMeterTelemetry)
            .where(SmartMeterTelemetry.meter_id == meter.id)
            .order_by(SmartMeterTelemetry.recorded_at.desc())
            .limit(1)
        ).scalar_one_or_none()

        prev_register = (
            _round_dec(prev_row.register_kwh)
            if prev_row is not None
            else _round_dec(meter.last_reading_kwh)
        )
        prev_ts = prev_row.recorded_at if prev_row is not None else None
        if prev_ts is not None and prev_ts.tzinfo is None:
            prev_ts = prev_ts.replace(tzinfo=timezone.utc)

        existing_timestamps = set(
            db.execute(
                select(SmartMeterTelemetry.recorded_at).where(
                    SmartMeterTelemetry.meter_id == meter.id,
                    SmartMeterTelemetry.recorded_at.in_([i.recorded_at for i in meter_items]),
                )
            ).scalars()
        )
        existing_utc = {
            ts.replace(tzinfo=timezone.utc) if ts.tzinfo is None else ts
            for ts in existing_timestamps
        }

        for item in meter_items:
            ts = (
                item.recorded_at.replace(tzinfo=timezone.utc)
                if item.recorded_at.tzinfo is None
                else item.recorded_at
            )
            if ts in existing_utc:
                continue

            reg = _round_dec(item.register_kwh)
            if reg < prev_register:
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                    detail=(
                        f"Telemetry rollback rejected for {serial} at {ts.isoformat()}: "
                        f"register {reg} < previous {prev_register}."
                    ),
                )

            gap = False
            if prev_ts is not None and (ts - prev_ts).total_seconds() > 2.5 * 3600:
                gap = True
                gaps_count += 1

            interval_kwh = ((reg - prev_register) * meter.multiplier).quantize(
                Decimal("0.001"), rounding=ROUND_HALF_UP
            )
            is_peak = 17 <= ts.hour <= 21

            row = SmartMeterTelemetry(
                meter_id=meter.id,
                connection_id=meter.connection_id,
                recorded_at=ts,
                register_kwh=reg,
                interval_kwh=interval_kwh,
                demand_kw=_round_dec(item.demand_kw),
                voltage_v=_round_dec(item.voltage_v),
                power_factor=_round_dec(item.power_factor, "0.001"),
                is_peak_hour=is_peak,
                gap_detected=gap,
                source=item.source,
            )
            db.add(row)
            inserted.append(row)
            telemetry_ingested_total.labels(source=item.source.value).inc()

            prev_register = reg
            prev_ts = ts
            meter.last_reading_kwh = reg
            meter.last_telemetry_at = ts

    db.flush()
    return inserted, gaps_count


def simulate_smart_meter_readings(
    db: Session,
    *,
    hours: int = 48,
    meter_id: int | None = None,
    inject_drop_anomaly: bool = False,
) -> tuple[list[SmartMeterTelemetry], int]:
    """Generate realistic hourly IoT readings for active smart meters."""
    filters = [Meter.status == MeterStatus.active, Meter.connection_id.is_not(None)]
    if meter_id is not None:
        filters.append(Meter.id == meter_id)
    else:
        filters.append(Meter.meter_type == MeterType.smart_ami)

    meters = list(
        db.execute(
            select(Meter)
            .options(joinedload(Meter.connection))
            .where(*filters)
            .order_by(Meter.id.asc())
        ).scalars()
    )
    if not meters:
        raise HTTPException(
            status_code=404,
            detail="No active smart meters found for simulation.",
        )

    now = datetime.now(timezone.utc).replace(minute=0, second=0, microsecond=0)
    batch: list[TelemetryIngestItem] = []

    for idx, meter in enumerate(meters):
        conn = meter.connection
        if not conn:
            continue

        latest_ts_row = db.execute(
            select(SmartMeterTelemetry.recorded_at)
            .where(SmartMeterTelemetry.meter_id == meter.id)
            .order_by(SmartMeterTelemetry.recorded_at.desc())
            .limit(1)
        ).scalar_one_or_none()

        if latest_ts_row is not None:
            base_start = (
                latest_ts_row.replace(tzinfo=timezone.utc)
                if latest_ts_row.tzinfo is None
                else latest_ts_row
            ) + timedelta(hours=1)
        else:
            base_start = now - timedelta(hours=hours)

        base_hourly = 0.42
        if conn.connection_type == ConnectionType.commercial:
            base_hourly = 2.40
        elif conn.connection_type == ConnectionType.industrial:
            base_hourly = 6.50

        running_reg = float(meter.last_reading_kwh)
        for h in range(hours):
            ts = base_start + timedelta(hours=h)
            hour_of_day = ts.hour
            diurnal = 1.0 + 0.55 * math.sin((hour_of_day - 7) * math.pi / 12)
            diurnal = max(0.35, diurnal)
            if 17 <= hour_of_day <= 21:
                diurnal *= 1.35

            if inject_drop_anomaly and idx == 0 and h >= max(0, hours - 12):
                diurnal *= 0.18

            kwh_step = round((base_hourly * diurnal) / float(meter.multiplier), 2)
            running_reg = round(running_reg + max(0.05, kwh_step), 2)
            demand_kw = round(kwh_step * float(meter.multiplier) * 1.25, 2)
            voltage = round(230.0 + math.sin(h * 0.6) * 3.2, 2)

            batch.append(
                TelemetryIngestItem(
                    meter_serial=meter.meter_serial,
                    recorded_at=ts,
                    register_kwh=Decimal(str(running_reg)),
                    demand_kw=Decimal(str(demand_kw)),
                    voltage_v=Decimal(str(voltage)),
                    power_factor=Decimal("0.975"),
                    source=TelemetrySource.simulator,
                )
            )

    return ingest_telemetry_items(db, batch)


def rollup_telemetry_to_monthly_reading(
    db: Session,
    billing_period: str,
    *,
    meter_id: int | None = None,
) -> list[MeterReading]:
    """Aggregate interval smart telemetry into monthly MeterReading records for billing."""
    year, month = (int(part) for part in billing_period.split("-"))
    start_dt = datetime(year, month, 1, tzinfo=timezone.utc)
    if month == 12:
        end_dt = datetime(year + 1, 1, 1, tzinfo=timezone.utc)
    else:
        end_dt = datetime(year, month + 1, 1, tzinfo=timezone.utc)

    filters = [
        SmartMeterTelemetry.recorded_at >= start_dt,
        SmartMeterTelemetry.recorded_at < end_dt,
    ]
    if meter_id is not None:
        filters.append(SmartMeterTelemetry.meter_id == meter_id)

    rows = list(
        db.execute(
            select(SmartMeterTelemetry)
            .options(joinedload(SmartMeterTelemetry.meter))
            .where(*filters)
            .order_by(SmartMeterTelemetry.meter_id.asc(), SmartMeterTelemetry.recorded_at.asc())
        ).scalars()
    )
    if not rows:
        return []

    grouped: dict[int, list[SmartMeterTelemetry]] = defaultdict(list)
    for row in rows:
        grouped[row.meter_id].append(row)

    created_or_updated: list[MeterReading] = []
    for m_id, t_rows in grouped.items():
        meter = t_rows[0].meter
        if not meter or meter.connection_id is None:
            continue

        total_kwh = sum((_round_dec(r.interval_kwh) for r in t_rows), Decimal("0.00")).quantize(
            Decimal("0.01")
        )
        peak_kwh = sum(
            (_round_dec(r.interval_kwh) for r in t_rows if r.is_peak_hour), Decimal("0.00")
        ).quantize(Decimal("0.01"))
        off_peak_kwh = max(Decimal("0.00"), (total_kwh - peak_kwh).quantize(Decimal("0.01")))
        peak_demand = max((_round_dec(r.demand_kw) for r in t_rows), default=Decimal("0.00"))

        last_reg = _round_dec(t_rows[-1].register_kwh)
        first_reg = max(
            Decimal("0.00"),
            (last_reg - (total_kwh / meter.multiplier)).quantize(Decimal("0.01")),
        )

        existing = db.execute(
            select(MeterReading).where(
                MeterReading.meter_id == m_id,
                MeterReading.billing_period == billing_period,
                MeterReading.reading_reason == MeterReadingReason.periodic,
            )
        ).scalar_one_or_none()

        if existing is not None:
            if existing.is_billed:
                continue
            existing.current_reading_kwh = last_reg
            existing.consumption_kwh = total_kwh
            existing.peak_kwh = peak_kwh
            existing.off_peak_kwh = off_peak_kwh
            existing.peak_demand_kw = peak_demand
            existing.reading_date = t_rows[-1].recorded_at.date()
            existing.reading_source = ReadingSource.smart_ami
            created_or_updated.append(existing)
        else:
            reading = MeterReading(
                meter_id=m_id,
                connection_id=meter.connection_id,
                billing_period=billing_period,
                reading_date=t_rows[-1].recorded_at.date(),
                previous_reading_kwh=first_reg,
                current_reading_kwh=last_reg,
                multiplier=meter.multiplier,
                consumption_kwh=total_kwh,
                peak_kwh=peak_kwh,
                off_peak_kwh=off_peak_kwh,
                peak_demand_kw=peak_demand,
                reading_source=ReadingSource.smart_ami,
                recorded_by="AMI Telemetry Rollup",
                is_billed=False,
            )
            db.add(reading)
            created_or_updated.append(reading)

    db.flush()
    return created_or_updated


def get_consumption_series(
    db: Session,
    *,
    granularity: str = "daily",
    connection_id: int | None = None,
    meter_id: int | None = None,
    customer_id: int | None = None,
) -> list[ConsumptionBucketOut]:
    """Return hourly, daily, or monthly consumption time series."""
    if granularity == "monthly":
        filters = []
        stmt = select(MeterReading).join(
            ElectricityConnection, MeterReading.connection_id == ElectricityConnection.id
        )
        if connection_id is not None:
            filters.append(MeterReading.connection_id == connection_id)
        if meter_id is not None:
            filters.append(MeterReading.meter_id == meter_id)
        if customer_id is not None:
            filters.append(ElectricityConnection.customer_id == customer_id)

        readings = list(
            db.execute(
                stmt.where(*filters).order_by(MeterReading.billing_period.asc())
            ).scalars()
        )
        buckets: dict[str, dict[str, object]] = {}
        for r in readings:
            b = buckets.setdefault(
                r.billing_period,
                {"kwh": Decimal("0.00"), "peak": Decimal("0.00"), "points": 0},
            )
            b["kwh"] = b["kwh"] + _round_dec(r.consumption_kwh)  # type: ignore[operator]
            if r.peak_demand_kw:
                b["peak"] = max(b["peak"], _round_dec(r.peak_demand_kw))  # type: ignore[type-var]
            b["points"] = int(b["points"]) + 1  # type: ignore[arg-type]

        return [
            ConsumptionBucketOut(
                bucket=k,
                kwh=v["kwh"],  # type: ignore[arg-type]
                peak_demand_kw=v["peak"],  # type: ignore[arg-type]
                avg_voltage_v=Decimal("230.00"),
                points=int(v["points"]),  # type: ignore[arg-type]
            )
            for k, v in sorted(buckets.items())[-12:]
        ]

    filters = []
    stmt = select(SmartMeterTelemetry).join(
        ElectricityConnection, SmartMeterTelemetry.connection_id == ElectricityConnection.id
    )
    if connection_id is not None:
        filters.append(SmartMeterTelemetry.connection_id == connection_id)
    if meter_id is not None:
        filters.append(SmartMeterTelemetry.meter_id == meter_id)
    if customer_id is not None:
        filters.append(ElectricityConnection.customer_id == customer_id)

    rows = list(
        db.execute(
            stmt.where(*filters).order_by(SmartMeterTelemetry.recorded_at.asc())
        ).scalars()
    )
    buckets = {}
    for row in rows:
        ts = row.recorded_at
        if granularity == "hourly":
            key = ts.strftime("%Y-%m-%d %H:00")
        else:
            key = ts.strftime("%Y-%m-%d")
        b = buckets.setdefault(
            key,
            {
                "kwh": Decimal("0.00"),
                "peak": Decimal("0.00"),
                "v_sum": Decimal("0.00"),
                "points": 0,
            },
        )
        b["kwh"] = b["kwh"] + _round_dec(row.interval_kwh)  # type: ignore[operator]
        b["peak"] = max(b["peak"], _round_dec(row.demand_kw))  # type: ignore[type-var]
        b["v_sum"] = b["v_sum"] + _round_dec(row.voltage_v)  # type: ignore[operator]
        b["points"] = int(b["points"]) + 1  # type: ignore[arg-type]

    limit = 48 if granularity == "hourly" else 30
    return [
        ConsumptionBucketOut(
            bucket=k,
            kwh=_round_dec(v["kwh"]),  # type: ignore[arg-type]
            peak_demand_kw=_round_dec(v["peak"]),  # type: ignore[arg-type]
            avg_voltage_v=(v["v_sum"] / Decimal(v["points"])).quantize(Decimal("0.01")),  # type: ignore[operator]
            points=int(v["points"]),  # type: ignore[arg-type]
        )
        for k, v in sorted(buckets.items())[-limit:]
    ]


def detect_missing_telemetry(db: Session, stale_hours: int = 6) -> list[MissingTelemetryOut]:
    smart_meters = list(
        db.execute(
            select(Meter)
            .options(joinedload(Meter.connection).joinedload(ElectricityConnection.customer))
            .where(
                Meter.status == MeterStatus.active,
                Meter.meter_type == MeterType.smart_ami,
                Meter.connection_id.is_not(None),
            )
            .order_by(Meter.id.asc())
        ).scalars()
    )
    now = datetime.now(timezone.utc)
    missing: list[MissingTelemetryOut] = []
    for meter in smart_meters:
        conn = meter.connection
        if not conn or not conn.customer:
            continue
        last_ts = meter.last_telemetry_at
        if last_ts is None:
            missing.append(
                MissingTelemetryOut(
                    meter_id=meter.id,
                    meter_serial=meter.meter_serial,
                    connection_id=conn.id,
                    connection_account_number=conn.account_number,
                    customer_name=conn.customer.full_name,
                    last_telemetry_at=None,
                    hours_since_last=None,
                    status="no_telemetry_ever",
                )
            )
            continue

        if last_ts.tzinfo is None:
            last_ts = last_ts.replace(tzinfo=timezone.utc)
        hours_diff = round((now - last_ts).total_seconds() / 3600.0, 1)
        if hours_diff > stale_hours:
            missing.append(
                MissingTelemetryOut(
                    meter_id=meter.id,
                    meter_serial=meter.meter_serial,
                    connection_id=conn.id,
                    connection_account_number=conn.account_number,
                    customer_name=conn.customer.full_name,
                    last_telemetry_at=last_ts,
                    hours_since_last=hours_diff,
                    status="stale_telemetry",
                )
            )
    return missing
