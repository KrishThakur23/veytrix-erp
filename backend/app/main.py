from __future__ import annotations

import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest
from sqlalchemy import text

from app.config import get_settings
from app.database import Base, SessionLocal, database_info, engine
from app.routers import (
    anomalies,
    audit,
    auth,
    billing,
    connections,
    customers,
    dashboard,
    field_ops,
    jobs,
    meters,
    payments,
    sap_isu,
    smart_meters,
    system,
)
from app.seed import seed_demo_data
from app.services.metrics import http_requests_total

settings = get_settings()
# uvicorn configures handlers for this logger, so the line shows in the server output.
startup_logger = logging.getLogger("uvicorn.error")


@asynccontextmanager
async def lifespan(_app: FastAPI):
    startup_logger.info(
        "Database: mode=%s backend=%s url=%s (from %s)",
        database_info.mode,
        database_info.backend,
        database_info.display_url,
        database_info.source,
    )
    if database_info.fallback_reason:
        startup_logger.warning(
            "Using the local SQLite fallback because the %s.", database_info.fallback_reason
        )
    Base.metadata.create_all(bind=engine)
    if settings.auto_seed_demo:
        db = SessionLocal()
        try:
            seed_demo_data(db)
        finally:
            db.close()
    yield


app = FastAPI(
    title=settings.app_name,
    version=settings.app_version,
    description=(
        "Veytrix ERP 2.0: Intelligent electricity distribution management platform with RBAC, "
        "audit trails, idempotent/reversible payments, smart meter telemetry, ML anomaly detection, "
        "field work orders, customer self-service, TOU/demand billing, and async SSE jobs."
    ),
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.middleware("http")
async def record_prometheus_http_metrics(request: Request, call_next):  # type: ignore[no-untyped-def]
    response = await call_next(request)
    if request.url.path != "/metrics":
        # Label by the route template (e.g. /api/v1/bills/{bill_id}), not the raw URL.
        # Raw paths put every id into its own time series and make Prometheus memory
        # grow without bound; unmatched paths (404 scans) are grouped together.
        route = request.scope.get("route")
        path_label = getattr(route, "path", None) or "unmatched"
        http_requests_total.labels(
            method=request.method,
            path=path_label,
            status_code=str(response.status_code),
        ).inc()
    return response


@app.get("/health", tags=["System"])
def health_check() -> dict[str, str]:
    db = SessionLocal()
    try:
        db.execute(text("SELECT 1"))
    finally:
        db.close()
    dialect = engine.dialect.name
    return {
        "status": "ok",
        "version": settings.app_version,
        "database_dialect": dialect,
        "service": settings.app_name,
    }


@app.get("/metrics", tags=["System"])
def prometheus_metrics() -> Response:
    return Response(content=generate_latest(), media_type=CONTENT_TYPE_LATEST)


app.include_router(auth.router)
app.include_router(audit.router)
app.include_router(dashboard.router)
app.include_router(customers.router)
app.include_router(connections.router)
app.include_router(meters.router)
app.include_router(smart_meters.router)
app.include_router(anomalies.router)
app.include_router(field_ops.router)
app.include_router(billing.router)
app.include_router(payments.router)
app.include_router(jobs.router)
app.include_router(system.router)
app.include_router(sap_isu.router)
