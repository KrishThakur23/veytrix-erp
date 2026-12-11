"""IS-U style meter reading plausibility check ("implausible meter reading results").

When a reading is recorded its consumption is compared with what the connection's own
history predicts: average daily consumption over the last readings x days since the
previous reading. A reading outside [expected x (1 - lower%), expected x (1 + upper%)]
is flagged *implausible*. Flagging never blocks the reading; it marks it for review, and
the reading is held back from SAP upload until it is approved or corrected.
"""

from __future__ import annotations

from datetime import datetime, timezone
from decimal import ROUND_HALF_UP, Decimal

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import Settings, get_settings
from app.models import (
    Bill,
    BillStatus,
    Meter,
    MeterReading,
    MeterReadingPlausibility,
    MeterReadingReason,
    PlausibilityStatus,
    User,
)

TWO_DP = Decimal("0.01")


def _q(value: Decimal, exp: Decimal = TWO_DP) -> Decimal:
    return value.quantize(exp, rounding=ROUND_HALF_UP)


def _history(db: Session, reading: MeterReading, limit: int) -> list[MeterReading]:
    """Earlier readings on the same connection, oldest first (at most limit + 1)."""
    rows = list(
        db.execute(
            select(MeterReading)
            .where(
                MeterReading.connection_id == reading.connection_id,
                MeterReading.id != reading.id,
                MeterReading.reading_date <= reading.reading_date,
            )
            .order_by(MeterReading.reading_date.desc(), MeterReading.id.desc())
            .limit(limit + 1)
        ).scalars()
    )
    rows.reverse()
    return rows


def evaluate_reading_plausibility(
    db: Session,
    reading: MeterReading,
    *,
    settings: Settings | None = None,
    now: datetime | None = None,
) -> MeterReadingPlausibility | None:
    """Create or refresh the plausibility result for ``reading``. Move-in readings are
    zero-consumption baselines and are not checked (returns None)."""
    if reading.reading_reason == MeterReadingReason.move_in:
        return None
    settings = settings or get_settings()
    now = now or datetime.now(timezone.utc)
    lower_pct = Decimal(str(max(0.0, settings.mr_plausibility_lower_tolerance_percent)))
    upper_pct = Decimal(str(max(0.0, settings.mr_plausibility_upper_tolerance_percent)))
    history = _history(db, reading, max(1, settings.mr_plausibility_history_readings))
    actual = _q(Decimal(str(reading.consumption_kwh)))

    check = db.execute(
        select(MeterReadingPlausibility).where(MeterReadingPlausibility.meter_reading_id == reading.id)
    ).scalar_one_or_none()
    if check is None:
        check = MeterReadingPlausibility(meter_reading_id=reading.id, connection_id=reading.connection_id)
        db.add(check)
    check.actual_kwh = actual
    check.checked_at = now
    check.days_since_last_reading = None
    check.avg_daily_kwh = check.expected_kwh = check.lower_limit_kwh = check.upper_limit_kwh = None
    check.deviation_percent = None

    if not history:
        check.status = PlausibilityStatus.no_history
        check.reason = "No earlier reading on this connection; plausibility not assessed."
        db.flush()
        return check

    days = (reading.reading_date - history[-1].reading_date).days
    check.days_since_last_reading = days
    total_kwh = Decimal("0")
    total_days = 0
    for prev, cur in zip(history, history[1:]):
        interval = (cur.reading_date - prev.reading_date).days
        if interval > 0 and cur.reading_reason != MeterReadingReason.move_in:
            total_kwh += Decimal(str(cur.consumption_kwh))
            total_days += interval
    if days <= 0 or total_days == 0:
        check.status = PlausibilityStatus.no_history
        check.reason = (
            "Reading date is not after the previous reading; plausibility not assessed."
            if days <= 0
            else "Not enough reading history to estimate expected consumption."
        )
        db.flush()
        return check

    avg_daily = total_kwh / Decimal(total_days)
    expected = _q(avg_daily * Decimal(days))
    lower = _q(max(Decimal("0"), expected * (Decimal("1") - lower_pct / Decimal("100"))))
    upper = _q(expected * (Decimal("1") + upper_pct / Decimal("100")))
    check.avg_daily_kwh = _q(avg_daily, Decimal("0.001"))
    check.expected_kwh = expected
    check.lower_limit_kwh = lower
    check.upper_limit_kwh = upper
    if expected > 0:
        check.deviation_percent = _q((actual - expected) / expected * Decimal("100"))

    window = f"expected {expected} kWh over {days} days, tolerance {lower}-{upper} kWh"
    if actual > upper:
        check.status = PlausibilityStatus.implausible
        check.reason = f"Consumption {actual} kWh is above the upper limit ({window})."
    elif actual < lower or (expected > 0 and actual == 0):
        check.status = PlausibilityStatus.implausible
        check.reason = f"Consumption {actual} kWh is below the lower limit ({window})."
    else:
        check.status = PlausibilityStatus.plausible
        check.reason = f"Consumption {actual} kWh within tolerance ({window})."
    db.flush()
    return check


def resolve_implausible_reading(
    db: Session,
    check: MeterReadingPlausibility,
    *,
    action: str,
    actor: User,
    corrected_reading_kwh: Decimal | None = None,
    note: str | None = None,
) -> MeterReadingPlausibility:
    """Approve an implausible reading as is, or correct its register value.

    A correction is only allowed while the reading is unbilled and is still the latest
    reading of its meter, because later readings and bills were computed from it.
    """
    if check.status != PlausibilityStatus.implausible:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Reading #{check.meter_reading_id} is {check.status.value}, not implausible.",
        )
    reading = db.get(MeterReading, check.meter_reading_id)
    if reading is None:  # pragma: no cover - cascade delete
        raise HTTPException(status_code=404, detail="Meter reading not found.")
    now = datetime.now(timezone.utc)

    if action == "approve":
        check.status = PlausibilityStatus.approved
    elif action == "correct":
        if corrected_reading_kwh is None:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail="corrected_reading_kwh is required to correct a reading.",
            )
        active_bill = db.execute(
            select(Bill.id).where(Bill.meter_reading_id == reading.id, Bill.status != BillStatus.void)
        ).scalar_one_or_none()
        if reading.is_billed or active_bill is not None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Reading is already billed; correct the invoice with a bill adjustment instead.",
            )
        later = db.execute(
            select(MeterReading.id).where(
                MeterReading.meter_id == reading.meter_id,
                MeterReading.id > reading.id,
            )
        ).first()
        if later is not None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="A later reading exists on this meter; only the latest reading can be corrected.",
            )
        corrected = _q(Decimal(str(corrected_reading_kwh)))
        if corrected < reading.previous_reading_kwh:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail=(
                    f"Corrected reading ({corrected} kWh) cannot be below the previous register "
                    f"({reading.previous_reading_kwh} kWh)."
                ),
            )
        check.original_reading_kwh = reading.current_reading_kwh
        reading.current_reading_kwh = corrected
        reading.consumption_kwh = _q((corrected - reading.previous_reading_kwh) * reading.multiplier)
        meter = db.get(Meter, reading.meter_id)
        if meter is not None:
            meter.last_reading_kwh = corrected
        check.actual_kwh = reading.consumption_kwh
        check.status = PlausibilityStatus.corrected
    else:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="action must be 'approve' or 'correct'.",
        )

    check.resolution_note = (note or "").strip()[:255] or None
    check.resolved_by_user_id = actor.id
    check.resolved_at = now
    db.flush()
    return check
