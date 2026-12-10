from __future__ import annotations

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


@router.post("/api/v1/auth/login", response_model=TokenResponse)
def login(
    payload: LoginRequest, request: Request, db: Session = Depends(get_db)
) -> TokenResponse:
    email = payload.email.strip().lower()
    user = db.execute(select(User).where(User.email == email)).scalar_one_or_none()
    if not user or not verify_password(payload.password, user.password_hash):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid email or password.",
        )
    if not user.is_active:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="This user account is disabled.",
        )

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
