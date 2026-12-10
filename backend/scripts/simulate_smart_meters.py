"""CLI Smart Meter IoT Telemetry Simulator for Veytrix ERP 2.0.

Usage:
    .venv/bin/python scripts/simulate_smart_meters.py --hours 24 --inject-anomaly
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.database import Base, SessionLocal, engine
from app.seed import seed_demo_data
from app.services.anomaly_detector import run_anomaly_detection_scan
from app.services.smart_meter_service import simulate_smart_meter_readings


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--hours", type=int, default=24)
    parser.add_argument("--meter-id", type=int, default=None)
    parser.add_argument("--inject-anomaly", action="store_true")
    parser.add_argument("--scan-anomalies", action="store_true")
    args = parser.parse_args()

    Base.metadata.create_all(bind=engine)
    db = SessionLocal()
    try:
        seed_demo_data(db)
        inserted, gaps = simulate_smart_meter_readings(
            db,
            hours=args.hours,
            meter_id=args.meter_id,
            inject_drop_anomaly=args.inject_anomaly,
        )
        alerts = 0
        if args.scan_anomalies:
            _, alerts, _ = run_anomaly_detection_scan(db)
        db.commit()
        print(
            f"Simulated {len(inserted)} smart meter telemetry intervals "
            f"(gaps={gaps}, new_anomaly_alerts={alerts})."
        )
    finally:
        db.close()


if __name__ == "__main__":
    main()
