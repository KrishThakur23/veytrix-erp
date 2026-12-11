from __future__ import annotations

import threading
import time
from collections import defaultdict, deque
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.database import get_db
from app.models import Customer, User, UserRole
from app.schemas import LoginRequest, TokenResponse, UserCreate, UserOut, UserUpdate
from app.services.audit import record_audit
from app.services.auth import (
    create_access_token,
    get_current_user,
    hash_password,
    require_roles,
    verify_password,
)

router = APIRouter(tags=["Authentication & Users"])

# Basic brute-force protection: after too many failed logins for one email from one client
# address, further attempts are refused for a while. In-process only; put a shared limiter
# (e.g. at the reverse proxy or in Redis) in front when running several API workers.
LOGIN_MAX_FAILURES = 10
LOGIN_WINDOW_SECONDS = 15 * 60
_failed_logins: dict[tuple[str, str], deque[float]] = defaultdict(deque)
_failed_logins_lock = threading.Lock()


def _recent_failures(key: tuple[str, str], now: float) -> deque[float]:
    attempts = _failed_logins[key]
    while attempts and now - attempts[0] > LOGIN_WINDOW_SECONDS:
        attempts.popleft()
    return attempts


def reset_login_throttle() -> None:
    with _failed_logins_lock:
        _failed_logins.clear()


@router.post("/api/v1/auth/login", response_model=TokenResponse)
def login(
    payload: LoginRequest, request: Request, db: Session = Depends(get_db)
) -> TokenResponse:
    email = payload.email.strip().lower()
    client_ip = request.client.host if request.client else "unknown"
    throttle_key = (client_ip, email)
    now = time.monotonic()
    with _failed_logins_lock:
        if len(_recent_failures(throttle_key, now)) >= LOGIN_MAX_FAILURES:
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail="Too many failed sign-in attempts. Please wait a few minutes and try again.",
            )
    user = db.execute(select(User).where(User.email == email)).scalar_one_or_none()
    if not user or not verify_password(payload.password, user.password_hash):
        with _failed_logins_lock:
            _recent_failures(throttle_key, now).append(now)
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid email or password.",
        )
    if not user.is_active:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="This user account is disabled.",
        )

    with _failed_logins_lock:
        _failed_logins.pop(throttle_key, None)
    user.last_login_at = datetime.now(timezone.utc)
    record_audit(
        db,
        actor=user,
        action="auth.login",
        entity_type="user",
        entity_id=user.id,
        entity_ref=user.email,
        customer_id=user.customer_id,
        summary=f"User {user.email} ({user.role.value}) signed in",
        ip_address=request.client.host if request.client else None,
    )
    db.commit()
    db.refresh(user)
    return TokenResponse(access_token=create_access_token(user), user=UserOut.model_validate(user))


@router.get("/api/v1/auth/me", response_model=UserOut)
def get_me(current_user: User = Depends(get_current_user)) -> UserOut:
    return UserOut.model_validate(current_user)


@router.get("/api/v1/users", response_model=list[UserOut])
def list_users(
    role: UserRole | None = None,
    db: Session = Depends(get_db),
    _actor: User = Depends(
        require_roles(
            UserRole.admin,
            UserRole.auditor,
            UserRole.billing_officer,
            UserRole.field_technician,
        )
    ),
) -> list[UserOut]:
    filters = []
    if role is not None:
        filters.append(User.role == role)
    users = list(db.execute(select(User).where(*filters).order_by(User.id.asc())).scalars())
    return [UserOut.model_validate(u) for u in users]


@router.post("/api/v1/users", response_model=UserOut, status_code=status.HTTP_201_CREATED)
def create_user(
    payload: UserCreate,
    db: Session = Depends(get_db),
    actor: User = Depends(require_roles(UserRole.admin)),
) -> UserOut:
    email = payload.email.strip().lower()
    if db.execute(select(User.id).where(User.email == email)).scalar_one_or_none() is not None:
        raise HTTPException(status_code=409, detail=f"User with email {email} already exists.")

    if payload.role == UserRole.customer:
        if not payload.customer_id or not db.get(Customer, payload.customer_id):
            raise HTTPException(
                status_code=422, detail="Customer portal users must link to a valid customer_id."
            )
    elif payload.customer_id is not None:
        raise HTTPException(
            status_code=422, detail="Only customer portal users can be linked to a customer_id."
        )

    user = User(
        email=email,
        full_name=payload.full_name.strip(),
        password_hash=hash_password(payload.password),
        role=payload.role,
        customer_id=payload.customer_id,
        is_active=True,
    )
    db.add(user)
    db.flush()
    record_audit(
        db,
        actor=actor,
        action="user.created",
        entity_type="user",
        entity_id=user.id,
        entity_ref=user.email,
        customer_id=user.customer_id,
        summary=f"Created {user.role.value} user {user.email}",
        after_state={"email": user.email, "role": user.role.value, "customer_id": user.customer_id},
    )
    db.commit()
    db.refresh(user)
    return UserOut.model_validate(user)


@router.patch("/api/v1/users/{user_id}", response_model=UserOut)
def update_user(
    user_id: int,
    payload: UserUpdate,
    db: Session = Depends(get_db),
    actor: User = Depends(require_roles(UserRole.admin)),
) -> UserOut:
    user = db.get(User, user_id)
    if not user:
        raise HTTPException(status_code=404, detail="User not found.")

    if user.id == actor.id and (
        payload.is_active is False or (payload.role is not None and payload.role != UserRole.admin)
    ):
        raise HTTPException(
            status_code=409,
            detail="You cannot disable your own account or remove your own admin role.",
        )
    new_role = payload.role if payload.role is not None else user.role
    if new_role == UserRole.customer and not user.customer_id:
        raise HTTPException(
            status_code=422, detail="Customer portal users must be linked to a customer account."
        )
    if user.role == UserRole.customer and new_role != UserRole.customer:
        raise HTTPException(
            status_code=422,
            detail="Customer portal accounts cannot be turned into staff accounts; create a new user.",
        )

    before = {"role": user.role.value, "is_active": user.is_active, "full_name": user.full_name}
    if payload.full_name is not None:
        user.full_name = payload.full_name.strip()
    if payload.role is not None:
        user.role = payload.role
    if payload.is_active is not None:
        user.is_active = payload.is_active
    if payload.password is not None:
        user.password_hash = hash_password(payload.password)

    record_audit(
        db,
        actor=actor,
        action="user.updated",
        entity_type="user",
        entity_id=user.id,
        entity_ref=user.email,
        summary=f"Updated user {user.email}",
        before_state=before,
        after_state={"role": user.role.value, "is_active": user.is_active, "full_name": user.full_name},
    )
    db.commit()
    db.refresh(user)
    return UserOut.model_validate(user)
