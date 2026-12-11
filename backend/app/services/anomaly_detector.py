from __future__ import annotations

import statistics
from collections import defaultdict
from decimal import Decimal, ROUND_HALF_UP

import numpy as np
from sklearn.ensemble import IsolationForest
from sqlalchemy import func, select
from sqlalchemy.orm import Session, joinedload

from app.models import (
    AnomalyAlert,
    AnomalyMethod,
    AnomalySeverity,
    AnomalyStatus,
    ConnectionStatus,
    ElectricityConnection,
    Meter,
    MeterReading,
    MeterReadingReason,
    MeterStatus,
)
from app.services.events_bus import event_bus
from app.services.metrics import anomaly_alerts_created_total, open_anomalies_gauge


def _d(val: float | Decimal) -> Decimal:
    return Decimal(str(val)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def run_anomaly_detection_scan(db: Session) -> tuple[int, int, int]:
    """Run Isolation Forest + statistical baseline anomaly detection across active connections.

    Note: Flagged anomalies are investigation signals (meter fault, occupancy change,
    reading error, or potential tampering), never proof of theft.
    Returns (scanned_connections, new_alerts_created, total_open_alerts).
    """
    connections = list(
        db.execute(
            select(ElectricityConnection)
            .options(
                joinedload(ElectricityConnection.customer),
                joinedload(ElectricityConnection.meters),
            )
            .where(ElectricityConnection.status == ConnectionStatus.active)
        ).unique().scalars()
    )
    if not connections:
        return 0, 0, 0

    readings = list(
        db.execute(
            select(MeterReading)
            # Move-in readings are zero-consumption baselines, not usage samples.
            .where(MeterReading.reading_reason != MeterReadingReason.move_in)
            .order_by(MeterReading.connection_id.asc(), MeterReading.billing_period.asc())
        ).scalars()
    )
    readings_by_conn: dict[int, list[MeterReading]] = defaultdict(list)
    for r in readings:
        readings_by_conn[r.connection_id].append(r)

    segment_values: dict[str, list[float]] = defaultdict(list)
    for conn in connections:
        conn_reads = readings_by_conn.get(conn.id, [])
        if conn_reads:
            segment_values[conn.connection_type.value].append(float(conn_reads[-1].consumption_kwh))

    segment_medians = {
        seg: (statistics.median(vals) if vals else 1.0) for seg, vals in segment_values.items()
    }

    existing_open_keys = set(
        db.execute(
            select(
                AnomalyAlert.connection_id,
                AnomalyAlert.billing_period,
                AnomalyAlert.detection_method,
            ).where(
                AnomalyAlert.status.in_(
                    [AnomalyStatus.open, AnomalyStatus.investigating]
                )
            )
        ).all()
    )

    candidates: list[dict[str, object]] = []
    feature_rows: list[list[float]] = []

    for conn in connections:
        conn_reads = readings_by_conn.get(conn.id, [])
        if len(conn_reads) < 2:
            continue

        latest = conn_reads[-1]
        history = [float(r.consumption_kwh) for r in conn_reads[:-1]]
        baseline_mean = statistics.mean(history)
        if baseline_mean <= 0:
            continue

        baseline_std = statistics.pstdev(history) if len(history) >= 2 else baseline_mean * 0.12
        actual = float(latest.consumption_kwh)
        ratio = actual / baseline_mean
        pct_change = ((actual - baseline_mean) / baseline_mean) * 100.0
        zscore = (actual - baseline_mean) / max(baseline_std, 10.0)
        seg_med = max(segment_medians.get(conn.connection_type.value, 1.0), 1.0)
        peer_ratio = actual / seg_med

        feature_rows.append([ratio, pct_change / 100.0, zscore, peer_ratio])
        candidates.append(
            {
                "conn": conn,
                "latest": latest,
                "baseline_mean": baseline_mean,
                "actual": actual,
                "ratio": ratio,
                "pct_change": pct_change,
                "zscore": zscore,
            }
        )

    ml_scores: list[float] = [0.0] * len(candidates)
    ml_outliers: list[bool] = [False] * len(candidates)

    if len(feature_rows) >= 5:
        X = np.array(feature_rows, dtype=float)
        model = IsolationForest(n_estimators=100, contamination=0.12, random_state=42)
        preds = model.fit_predict(X)
        raw_scores = -model.decision_function(X)
        min_s, max_s = float(np.min(raw_scores)), float(np.max(raw_scores))
        span = max(max_s - min_s, 1e-6)
        for i in range(len(candidates)):
            ml_scores[i] = round((float(raw_scores[i]) - min_s) / span, 4)
            ml_outliers[i] = bool(preds[i] == -1)

    new_alerts = 0
    for idx, item in enumerate(candidates):
        conn: ElectricityConnection = item["conn"]  # type: ignore[assignment]
        latest: MeterReading = item["latest"]  # type: ignore[assignment]
        baseline_mean: float = item["baseline_mean"]  # type: ignore[assignment]
        actual: float = item["actual"]  # type: ignore[assignment]
        ratio: float = item["ratio"]  # type: ignore[assignment]
        pct_change: float = item["pct_change"]  # type: ignore[assignment]
        zscore: float = item["zscore"]  # type: ignore[assignment]

        is_zero_tamper = actual == 0.0 and baseline_mean > 40.0
        is_sharp_drop = ratio <= 0.45 and baseline_mean >= 50.0
        is_sharp_spike = ratio >= 2.5 and baseline_mean >= 50.0
        is_ml_flag = ml_outliers[idx] and (abs(pct_change) >= 35.0 or abs(zscore) >= 2.0)

        if not (is_zero_tamper or is_sharp_drop or is_sharp_spike or is_ml_flag):
            continue

        if is_zero_tamper:
            method = AnomalyMethod.tamper_zero_read
            severity = AnomalySeverity.critical
            score = Decimal("0.9800")
            summary = (
                f"Zero consumption recorded ({actual:.1f} kWh) vs {baseline_mean:.1f} kWh historical "
                "baseline. Investigation signal: inspect for stopped meter, wiring fault, or tampering."
            )
        elif is_ml_flag and (is_sharp_drop or is_sharp_spike):
            method = AnomalyMethod.isolation_forest
            severity = AnomalySeverity.critical if ratio <= 0.30 else AnomalySeverity.high
            score = Decimal(str(max(0.75, ml_scores[idx]))).quantize(Decimal("0.0001"))
            direction = "drop" if pct_change < 0 else "surge"
            summary = (
                f"Isolation Forest flagged an unusual {abs(pct_change):.1f}% {direction} "
                f"({actual:.1f} kWh vs {baseline_mean:.1f} kWh baseline). Investigation signal: "
                "verify meter calibration, occupancy change, or tampering."
            )
        elif is_sharp_drop or is_sharp_spike:
            method = AnomalyMethod.statistical_zscore
            severity = AnomalySeverity.high if abs(pct_change) >= 60 else AnomalySeverity.medium
            score = Decimal(str(min(0.95, 0.55 + abs(zscore) * 0.08))).quantize(Decimal("0.0001"))
            direction = "drop" if pct_change < 0 else "spike"
            summary = (
                f"Statistical baseline detected a {abs(pct_change):.1f}% consumption {direction} "
                f"({actual:.1f} kWh vs {baseline_mean:.1f} kWh average). Requires field inspection."
            )
        else:
            method = AnomalyMethod.isolation_forest
            severity = AnomalySeverity.medium
            score = Decimal(str(ml_scores[idx])).quantize(Decimal("0.0001"))
            summary = (
                f"Isolation Forest detected an outlier load pattern ({actual:.1f} kWh vs "
                f"{baseline_mean:.1f} kWh baseline). Recommended for routine review."
            )

        dedup_key = (conn.id, latest.billing_period, method)
        if dedup_key in existing_open_keys:
            continue

        active_meter = next((m for m in conn.meters if m.status == MeterStatus.active), None)
        alert = AnomalyAlert(
            connection_id=conn.id,
            meter_id=active_meter.id if active_meter else latest.meter_id,
            billing_period=latest.billing_period,
            detection_method=method,
            severity=severity,
            anomaly_score=score,
            expected_kwh=_d(baseline_mean),
            actual_kwh=_d(actual),
            deviation_percent=_d(pct_change),
            summary=summary,
            status=AnomalyStatus.open,
        )
        db.add(alert)
        existing_open_keys.add(dedup_key)
        new_alerts += 1
        anomaly_alerts_created_total.labels(method=method.value).inc()

    db.flush()
    total_open = int(
        db.execute(
            select(func.count(AnomalyAlert.id)).where(
                AnomalyAlert.status.in_([AnomalyStatus.open, AnomalyStatus.investigating])
            )
        ).scalar_one()
    )
    open_anomalies_gauge.set(total_open)

    if new_alerts > 0:
        event_bus.publish(
            "anomaly_detected",
            {"new_alerts": new_alerts, "total_open_alerts": total_open},
        )

    return len(connections), new_alerts, total_open
