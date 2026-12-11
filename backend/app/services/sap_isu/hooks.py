"""Best-effort hooks that queue SAP IS-U syncs from the regular API endpoints.

Call these *after* the endpoint has committed its own work. They do nothing while
SAP_ISU_ENABLED is false, and any error is logged and rolled back so that SAP problems
never break the business request that triggered them.
"""

from __future__ import annotations

import logging

from sqlalchemy.orm import Session

from app.config import get_settings

logger = logging.getLogger(__name__)


def notify_entity_changed(
    db: Session,
    entity_type: str,
    entity_ids: int | list[int],
    *,
    operation: str = "upsert",
    actor_email: str | None = None,
) -> None:
    if not get_settings().sap_isu_enabled:
        return
    ids = [entity_ids] if isinstance(entity_ids, int) else list(entity_ids)
    if not ids:
        return
    try:
        from app.services.sap_isu.service import enqueue_sync

        for entity_id in ids:
            enqueue_sync(db, entity_type, entity_id, operation=operation, requested_by=actor_email)
        db.commit()
    except Exception:  # noqa: BLE001 - never fail the caller because of SAP sync
        logger.exception("Could not queue SAP IS-U sync for %s %s", entity_type, ids)
        db.rollback()
