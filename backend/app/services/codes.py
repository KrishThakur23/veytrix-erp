from __future__ import annotations

from typing import Any

from sqlalchemy import desc, select
from sqlalchemy.orm import Session


def next_code_sequence(
    db: Session,
    column: Any,
    prefix: str,
    start: int = 1,
) -> int:
    """Return the next integer sequence number for codes formatted as `<prefix>-<number>`."""
    stmt = (
        select(column)
        .where(column.like(f"{prefix}-%"))
        .order_by(desc(column))
        .limit(1)
    )
    latest = db.execute(stmt).scalar_one_or_none()
    if not latest:
        return start
    try:
        suffix = str(latest).rsplit("-", 1)[-1]
        return max(int(suffix) + 1, start)
    except ValueError:
        return start


def format_code(prefix: str, number: int, width: int = 6) -> str:
    return f"{prefix}-{number:0{width}d}"


def generate_next_code(
    db: Session,
    column: Any,
    prefix: str,
    width: int = 6,
    start: int = 1,
) -> str:
    seq = next_code_sequence(db, column, prefix=prefix, start=start)
    return format_code(prefix, seq, width=width)
