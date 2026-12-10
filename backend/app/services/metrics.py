from __future__ import annotations

from prometheus_client import Counter, Gauge

http_requests_total = Counter(
    "veytrix_http_requests_total",
    "Total HTTP requests served by Veytrix ERP",
    ["method", "path", "status_code"],
)

bills_generated_total = Counter(
    "veytrix_bills_generated_total",
    "Total electricity bills generated",
    ["mode"],
)

payments_recorded_total = Counter(
    "veytrix_payments_recorded_total",
    "Total customer payments processed",
    ["method"],
)

telemetry_ingested_total = Counter(
    "veytrix_telemetry_ingested_total",
    "Total smart meter telemetry intervals ingested",
    ["source"],
)

anomaly_alerts_created_total = Counter(
    "veytrix_anomaly_alerts_created_total",
    "Total consumption anomaly alerts raised",
    ["method"],
)

open_anomalies_gauge = Gauge(
    "veytrix_open_anomalies",
    "Current count of open or investigating consumption anomalies",
)
