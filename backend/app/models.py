from __future__ import annotations

import enum
from datetime import date, datetime, timezone
from decimal import Decimal

from sqlalchemy import (
    Boolean,
    Date,
    DateTime,
    Enum as SAEnum,
    ForeignKey,
    Index,
    Integer,
    JSON,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database import Base


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class UserRole(str, enum.Enum):
    admin = "admin"
    billing_officer = "billing_officer"
    field_technician = "field_technician"
    cashier = "cashier"
    auditor = "auditor"
    customer = "customer"


class CustomerStatus(str, enum.Enum):
    active = "active"
    suspended = "suspended"
    closed = "closed"


class ConnectionType(str, enum.Enum):
    residential = "residential"
    commercial = "commercial"
    industrial = "industrial"


class ConnectionStatus(str, enum.Enum):
    pending = "pending"
    active = "active"
    disconnected = "disconnected"
    closed = "closed"


class ConnectionEventType(str, enum.Enum):
    created = "created"
    activated = "activated"
    disconnected = "disconnected"
    reconnected = "reconnected"
    closed = "closed"
    meter_assigned = "meter_assigned"
    meter_replaced = "meter_replaced"
    tariff_changed = "tariff_changed"


class MeterType(str, enum.Enum):
    single_phase = "single_phase"
    three_phase = "three_phase"
    smart_ami = "smart_ami"


class MeterStatus(str, enum.Enum):
    in_stock = "in_stock"
    active = "active"
    faulty = "faulty"
    retired = "retired"


class ReadingSource(str, enum.Enum):
    manual = "manual"
    smart_ami = "smart_ami"
    estimated = "estimated"


class MeterReadingReason(str, enum.Enum):
    """Why a reading was taken (IS-U "meter reading reason")."""

    periodic = "periodic"
    move_in = "move_in"
    move_out = "move_out"
    interim = "interim"


class PlausibilityStatus(str, enum.Enum):
    plausible = "plausible"
    implausible = "implausible"
    no_history = "no_history"
    approved = "approved"
    corrected = "corrected"


class DunningNoticeStatus(str, enum.Enum):
    issued = "issued"
    cleared = "cleared"


class SapIsuSyncStatus(str, enum.Enum):
    pending = "pending"
    waiting = "waiting"
    success = "success"
    failed = "failed"
    dead = "dead"


class TariffBillingModel(str, enum.Enum):
    tiered = "tiered"
    time_of_use = "time_of_use"
    demand_tiered = "demand_tiered"
    seasonal = "seasonal"


class BillStatus(str, enum.Enum):
    unpaid = "unpaid"
    partially_paid = "partially_paid"
    paid = "paid"
    overdue = "overdue"
    void = "void"


class BillLineType(str, enum.Enum):
    energy_slab = "energy_slab"
    tou_peak = "tou_peak"
    tou_off_peak = "tou_off_peak"
    demand_charge = "demand_charge"
    fixed_charge = "fixed_charge"
    fuel_adjustment = "fuel_adjustment"
    reconnection_fee = "reconnection_fee"
    other_charge = "other_charge"
    subsidy_discount = "subsidy_discount"
    adjustment = "adjustment"
    tax = "tax"


class BillAdjustmentType(str, enum.Enum):
    credit_note = "credit_note"
    debit_note = "debit_note"
    late_fee = "late_fee"
    subsidy_correction = "subsidy_correction"


class PaymentMethod(str, enum.Enum):
    cash = "cash"
    bank_transfer = "bank_transfer"
    card = "card"
    online_upi = "online_upi"
    check = "check"


class PaymentStatus(str, enum.Enum):
    completed = "completed"
    reversed = "reversed"
    refunded = "refunded"


class TelemetrySource(str, enum.Enum):
    iot_push = "iot_push"
    simulator = "simulator"
    ami_batch = "ami_batch"


class AnomalyMethod(str, enum.Enum):
    isolation_forest = "isolation_forest"
    statistical_zscore = "statistical_zscore"
    missing_telemetry = "missing_telemetry"
    tamper_zero_read = "tamper_zero_read"


class AnomalySeverity(str, enum.Enum):
    low = "low"
    medium = "medium"
    high = "high"
    critical = "critical"


class AnomalyStatus(str, enum.Enum):
    open = "open"
    investigating = "investigating"
    confirmed_issue = "confirmed_issue"
    false_positive = "false_positive"
    resolved = "resolved"


class WorkOrderType(str, enum.Enum):
    faulty_meter = "faulty_meter"
    meter_install = "meter_install"
    meter_replace = "meter_replace"
    disconnection = "disconnection"
    reconnection = "reconnection"
    anomaly_inspection = "anomaly_inspection"
    general_complaint = "general_complaint"


class WorkOrderPriority(str, enum.Enum):
    low = "low"
    medium = "medium"
    high = "high"
    urgent = "urgent"


class WorkOrderStatus(str, enum.Enum):
    open = "open"
    assigned = "assigned"
    in_progress = "in_progress"
    completed = "completed"
    cancelled = "cancelled"


class BillingJobStatus(str, enum.Enum):
    queued = "queued"
    running = "running"
    completed = "completed"
    completed_with_errors = "completed_with_errors"
    failed = "failed"


def _enum_col(enum_cls: type[enum.Enum], length: int = 36) -> SAEnum:
    return SAEnum(enum_cls, native_enum=False, length=length)


class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    email: Mapped[str] = mapped_column(String(180), unique=True, index=True, nullable=False)
    full_name: Mapped[str] = mapped_column(String(160), nullable=False)
    password_hash: Mapped[str] = mapped_column(String(255), nullable=False)
    role: Mapped[UserRole] = mapped_column(_enum_col(UserRole), nullable=False, index=True)
    customer_id: Mapped[int | None] = mapped_column(
        ForeignKey("customers.id", ondelete="SET NULL"), nullable=True, index=True
    )
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    last_login_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    customer: Mapped[Customer | None] = relationship(back_populates="users")


class AuditLog(Base):
    __tablename__ = "audit_logs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    actor_user_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True
    )
    actor_email: Mapped[str] = mapped_column(String(180), nullable=False)
    actor_role: Mapped[str] = mapped_column(String(36), nullable=False, index=True)
    action: Mapped[str] = mapped_column(String(80), nullable=False, index=True)
    entity_type: Mapped[str] = mapped_column(String(60), nullable=False, index=True)
    entity_id: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)
    entity_ref: Mapped[str | None] = mapped_column(String(80), nullable=True)
    customer_id: Mapped[int | None] = mapped_column(
        ForeignKey("customers.id", ondelete="SET NULL"), nullable=True, index=True
    )
    summary: Mapped[str] = mapped_column(String(255), nullable=False)
    before_state: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    after_state: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    ip_address: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, nullable=False, index=True
    )


class IdempotencyRecord(Base):
    __tablename__ = "idempotency_keys"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    key: Mapped[str] = mapped_column(String(128), nullable=False)
    endpoint: Mapped[str] = mapped_column(String(120), nullable=False)
    actor_user_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    request_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    response_status: Mapped[int] = mapped_column(Integer, nullable=False)
    response_body: Mapped[dict] = mapped_column(JSON, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)

    __table_args__ = (
        UniqueConstraint("key", "endpoint", name="uq_idempotency_key_endpoint"),
    )


class Customer(Base):
    __tablename__ = "customers"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    customer_code: Mapped[str] = mapped_column(String(32), unique=True, index=True, nullable=False)
    full_name: Mapped[str] = mapped_column(String(160), nullable=False, index=True)
    email: Mapped[str] = mapped_column(String(180), unique=True, index=True, nullable=False)
    phone: Mapped[str] = mapped_column(String(32), index=True, nullable=False)
    national_id: Mapped[str | None] = mapped_column(String(64), unique=True, nullable=True)
    address: Mapped[str] = mapped_column(String(255), nullable=False)
    city: Mapped[str] = mapped_column(String(100), nullable=False)
    postal_code: Mapped[str] = mapped_column(String(20), nullable=False)
    account_status: Mapped[CustomerStatus] = mapped_column(
        _enum_col(CustomerStatus), default=CustomerStatus.active, nullable=False, index=True
    )
    credit_balance: Mapped[Decimal] = mapped_column(
        Numeric(12, 2), default=Decimal("0.00"), nullable=False
    )
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False
    )

    users: Mapped[list[User]] = relationship(back_populates="customer")
    connections: Mapped[list[ElectricityConnection]] = relationship(
        back_populates="customer", cascade="all, delete-orphan"
    )
    bills: Mapped[list[Bill]] = relationship(back_populates="customer")
    payments: Mapped[list[Payment]] = relationship(back_populates="customer")
    work_orders: Mapped[list[FieldWorkOrder]] = relationship(back_populates="customer")


class TariffPlan(Base):
    __tablename__ = "tariff_plans"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    code: Mapped[str] = mapped_column(String(32), index=True, nullable=False)
    version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    parent_tariff_id: Mapped[int | None] = mapped_column(
        ForeignKey("tariff_plans.id", ondelete="SET NULL"), nullable=True
    )
    name: Mapped[str] = mapped_column(String(140), nullable=False)
    connection_type: Mapped[ConnectionType] = mapped_column(
        _enum_col(ConnectionType), nullable=False, index=True
    )
    billing_model: Mapped[TariffBillingModel] = mapped_column(
        _enum_col(TariffBillingModel), default=TariffBillingModel.tiered, nullable=False
    )
    fixed_monthly_charge: Mapped[Decimal] = mapped_column(Numeric(10, 2), nullable=False)
    fuel_adjustment_per_kwh: Mapped[Decimal] = mapped_column(
        Numeric(8, 4), default=Decimal("0.0000"), nullable=False
    )
    peak_rate_per_kwh: Mapped[Decimal | None] = mapped_column(Numeric(10, 4), nullable=True)
    off_peak_rate_per_kwh: Mapped[Decimal | None] = mapped_column(Numeric(10, 4), nullable=True)
    demand_charge_per_kw: Mapped[Decimal] = mapped_column(
        Numeric(10, 2), default=Decimal("0.00"), nullable=False
    )
    seasonal_multiplier: Mapped[Decimal] = mapped_column(
        Numeric(5, 3), default=Decimal("1.000"), nullable=False
    )
    subsidy_percent: Mapped[Decimal] = mapped_column(
        Numeric(5, 2), default=Decimal("0.00"), nullable=False
    )
    subsidy_max_kwh: Mapped[Decimal | None] = mapped_column(Numeric(12, 2), nullable=True)
    tax_rate_percent: Mapped[Decimal] = mapped_column(
        Numeric(5, 2), default=Decimal("0.00"), nullable=False
    )
    late_fee_percent: Mapped[Decimal] = mapped_column(
        Numeric(5, 2), default=Decimal("2.00"), nullable=False
    )
    reconnection_fee: Mapped[Decimal] = mapped_column(
        Numeric(10, 2), default=Decimal("25.00"), nullable=False
    )
    effective_from: Mapped[date] = mapped_column(Date, default=date.today, nullable=False)
    effective_to: Mapped[date | None] = mapped_column(Date, nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    is_default: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)

    slabs: Mapped[list[TariffSlab]] = relationship(
        back_populates="tariff_plan",
        cascade="all, delete-orphan",
        order_by="TariffSlab.tier_order",
    )
    connections: Mapped[list[ElectricityConnection]] = relationship(back_populates="tariff_plan")

    __table_args__ = (
        UniqueConstraint("code", "version", name="uq_tariff_code_version"),
    )


class TariffSlab(Base):
    __tablename__ = "tariff_slabs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    tariff_plan_id: Mapped[int] = mapped_column(
        ForeignKey("tariff_plans.id", ondelete="CASCADE"), nullable=False, index=True
    )
    tier_order: Mapped[int] = mapped_column(Integer, nullable=False)
    min_kwh: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    max_kwh: Mapped[Decimal | None] = mapped_column(Numeric(12, 2), nullable=True)
    rate_per_kwh: Mapped[Decimal] = mapped_column(Numeric(10, 4), nullable=False)

    tariff_plan: Mapped[TariffPlan] = relationship(back_populates="slabs")

    __table_args__ = (
        UniqueConstraint("tariff_plan_id", "tier_order", name="uq_tariff_slab_order"),
    )


class ElectricityConnection(Base):
    __tablename__ = "electricity_connections"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    account_number: Mapped[str] = mapped_column(String(32), unique=True, index=True, nullable=False)
    customer_id: Mapped[int] = mapped_column(
        ForeignKey("customers.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    tariff_plan_id: Mapped[int] = mapped_column(
        ForeignKey("tariff_plans.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    connection_type: Mapped[ConnectionType] = mapped_column(
        _enum_col(ConnectionType), nullable=False, index=True
    )
    service_address: Mapped[str] = mapped_column(String(255), nullable=False)
    feeder_zone: Mapped[str] = mapped_column(String(100), nullable=False, index=True)
    sanctioned_load_kw: Mapped[Decimal] = mapped_column(
        Numeric(8, 2), default=Decimal("5.00"), nullable=False
    )
    status: Mapped[ConnectionStatus] = mapped_column(
        _enum_col(ConnectionStatus), default=ConnectionStatus.active, nullable=False, index=True
    )
    pending_reconnection_fee: Mapped[Decimal] = mapped_column(
        Numeric(10, 2), default=Decimal("0.00"), nullable=False
    )
    connected_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    disconnected_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    reconnected_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    disconnection_reason: Mapped[str | None] = mapped_column(String(255), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False
    )

    customer: Mapped[Customer] = relationship(back_populates="connections")
    tariff_plan: Mapped[TariffPlan] = relationship(back_populates="connections")
    meters: Mapped[list[Meter]] = relationship(back_populates="connection")
    events: Mapped[list[ConnectionEvent]] = relationship(
        back_populates="connection",
        cascade="all, delete-orphan",
        order_by="ConnectionEvent.occurred_at.desc()",
    )
    readings: Mapped[list[MeterReading]] = relationship(back_populates="connection")
    bills: Mapped[list[Bill]] = relationship(back_populates="connection")
    telemetry: Mapped[list[SmartMeterTelemetry]] = relationship(back_populates="connection")
    anomalies: Mapped[list[AnomalyAlert]] = relationship(back_populates="connection")
    work_orders: Mapped[list[FieldWorkOrder]] = relationship(back_populates="connection")


class ConnectionEvent(Base):
    __tablename__ = "connection_events"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    connection_id: Mapped[int] = mapped_column(
        ForeignKey("electricity_connections.id", ondelete="CASCADE"), nullable=False, index=True
    )
    event_type: Mapped[ConnectionEventType] = mapped_column(
        _enum_col(ConnectionEventType), nullable=False
    )
    previous_status: Mapped[str | None] = mapped_column(String(32), nullable=True)
    new_status: Mapped[str | None] = mapped_column(String(32), nullable=True)
    reason: Mapped[str | None] = mapped_column(String(255), nullable=True)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    actor_email: Mapped[str | None] = mapped_column(String(180), nullable=True)
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)

    connection: Mapped[ElectricityConnection] = relationship(back_populates="events")


class Meter(Base):
    __tablename__ = "meters"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    meter_serial: Mapped[str] = mapped_column(String(64), unique=True, index=True, nullable=False)
    connection_id: Mapped[int | None] = mapped_column(
        ForeignKey("electricity_connections.id", ondelete="SET NULL"), nullable=True, index=True
    )
    meter_type: Mapped[MeterType] = mapped_column(_enum_col(MeterType), nullable=False)
    manufacturer: Mapped[str] = mapped_column(String(100), nullable=False)
    model_number: Mapped[str] = mapped_column(String(100), nullable=False)
    multiplier: Mapped[Decimal] = mapped_column(Numeric(8, 2), default=Decimal("1.00"), nullable=False)
    initial_reading_kwh: Mapped[Decimal] = mapped_column(
        Numeric(12, 2), default=Decimal("0.00"), nullable=False
    )
    last_reading_kwh: Mapped[Decimal] = mapped_column(
        Numeric(12, 2), default=Decimal("0.00"), nullable=False
    )
    status: Mapped[MeterStatus] = mapped_column(
        _enum_col(MeterStatus), default=MeterStatus.in_stock, nullable=False, index=True
    )
    installed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    removed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_telemetry_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)

    connection: Mapped[ElectricityConnection | None] = relationship(back_populates="meters")
    readings: Mapped[list[MeterReading]] = relationship(back_populates="meter")
    telemetry: Mapped[list[SmartMeterTelemetry]] = relationship(back_populates="meter")

    __table_args__ = (
        Index(
            "uq_active_meter_per_connection",
            "connection_id",
            unique=True,
            postgresql_where=text("status = 'active' AND connection_id IS NOT NULL"),
            sqlite_where=text("status = 'active' AND connection_id IS NOT NULL"),
        ),
    )


class MeterReading(Base):
    __tablename__ = "meter_readings"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    meter_id: Mapped[int] = mapped_column(
        ForeignKey("meters.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    connection_id: Mapped[int] = mapped_column(
        ForeignKey("electricity_connections.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    billing_period: Mapped[str] = mapped_column(String(7), nullable=False, index=True)
    reading_date: Mapped[date] = mapped_column(Date, nullable=False)
    previous_reading_kwh: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    current_reading_kwh: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    multiplier: Mapped[Decimal] = mapped_column(Numeric(8, 2), default=Decimal("1.00"), nullable=False)
    consumption_kwh: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    peak_kwh: Mapped[Decimal | None] = mapped_column(Numeric(12, 2), nullable=True)
    off_peak_kwh: Mapped[Decimal | None] = mapped_column(Numeric(12, 2), nullable=True)
    peak_demand_kw: Mapped[Decimal | None] = mapped_column(Numeric(8, 2), nullable=True)
    is_estimated: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    reading_source: Mapped[ReadingSource] = mapped_column(
        _enum_col(ReadingSource), default=ReadingSource.manual, nullable=False
    )
    recorded_by: Mapped[str] = mapped_column(String(100), default="Field Operator", nullable=False)
    notes: Mapped[str | None] = mapped_column(String(255), nullable=True)
    # Periodic readings stay unique per meter and billing period (partial unique index
    # below); move-in / move-out readings may share a period, e.g. a mid-month tenant
    # change or several tenant changes on one meter within a month.
    reading_reason: Mapped[MeterReadingReason] = mapped_column(
        _enum_col(MeterReadingReason, length=20),
        default=MeterReadingReason.periodic,
        server_default=MeterReadingReason.periodic.value,
        nullable=False,
    )
    is_billed: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)

    meter: Mapped[Meter] = relationship(back_populates="readings")
    connection: Mapped[ElectricityConnection] = relationship(back_populates="readings")
    bills: Mapped[list[Bill]] = relationship(back_populates="meter_reading")

    __table_args__ = (
        Index(
            "uq_periodic_meter_reading_period",
            "meter_id",
            "billing_period",
            unique=True,
            postgresql_where=text("reading_reason = 'periodic'"),
            sqlite_where=text("reading_reason = 'periodic'"),
        ),
    )


class SmartMeterTelemetry(Base):
    __tablename__ = "smart_meter_telemetry"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    meter_id: Mapped[int] = mapped_column(
        ForeignKey("meters.id", ondelete="CASCADE"), nullable=False, index=True
    )
    connection_id: Mapped[int] = mapped_column(
        ForeignKey("electricity_connections.id", ondelete="CASCADE"), nullable=False, index=True
    )
    recorded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, index=True)
    register_kwh: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    interval_kwh: Mapped[Decimal] = mapped_column(Numeric(12, 3), nullable=False)
    demand_kw: Mapped[Decimal] = mapped_column(Numeric(8, 2), default=Decimal("0.00"), nullable=False)
    voltage_v: Mapped[Decimal] = mapped_column(Numeric(6, 2), default=Decimal("230.00"), nullable=False)
    power_factor: Mapped[Decimal] = mapped_column(Numeric(4, 3), default=Decimal("0.980"), nullable=False)
    is_peak_hour: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    gap_detected: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    source: Mapped[TelemetrySource] = mapped_column(
        _enum_col(TelemetrySource), default=TelemetrySource.iot_push, nullable=False
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)

    meter: Mapped[Meter] = relationship(back_populates="telemetry")
    connection: Mapped[ElectricityConnection] = relationship(back_populates="telemetry")

    __table_args__ = (
        UniqueConstraint("meter_id", "recorded_at", name="uq_telemetry_meter_ts"),
    )


class Bill(Base):
    __tablename__ = "bills"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    invoice_number: Mapped[str] = mapped_column(String(40), unique=True, index=True, nullable=False)
    customer_id: Mapped[int] = mapped_column(
        ForeignKey("customers.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    connection_id: Mapped[int] = mapped_column(
        ForeignKey("electricity_connections.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    meter_reading_id: Mapped[int | None] = mapped_column(
        ForeignKey("meter_readings.id", ondelete="SET NULL"), nullable=True, index=True
    )
    tariff_plan_id: Mapped[int] = mapped_column(
        ForeignKey("tariff_plans.id", ondelete="RESTRICT"), nullable=False
    )
    billing_period: Mapped[str] = mapped_column(String(7), nullable=False, index=True)
    previous_reading_kwh: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    current_reading_kwh: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    consumption_kwh: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    energy_charge: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    fixed_charge: Mapped[Decimal] = mapped_column(Numeric(10, 2), nullable=False)
    demand_charge: Mapped[Decimal] = mapped_column(
        Numeric(10, 2), default=Decimal("0.00"), nullable=False
    )
    fuel_adjustment_charge: Mapped[Decimal] = mapped_column(
        Numeric(10, 2), default=Decimal("0.00"), nullable=False
    )
    additional_charges: Mapped[Decimal] = mapped_column(
        Numeric(10, 2), default=Decimal("0.00"), nullable=False
    )
    subsidy_discount: Mapped[Decimal] = mapped_column(
        Numeric(10, 2), default=Decimal("0.00"), nullable=False
    )
    adjustment_amount: Mapped[Decimal] = mapped_column(
        Numeric(10, 2), default=Decimal("0.00"), nullable=False
    )
    subtotal: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    tax_rate_percent: Mapped[Decimal] = mapped_column(Numeric(5, 2), nullable=False)
    tax_amount: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    total_amount: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    credit_applied: Mapped[Decimal] = mapped_column(
        Numeric(12, 2), default=Decimal("0.00"), nullable=False
    )
    amount_paid: Mapped[Decimal] = mapped_column(
        Numeric(12, 2), default=Decimal("0.00"), nullable=False
    )
    balance_due: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    is_estimated: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    status: Mapped[BillStatus] = mapped_column(
        _enum_col(BillStatus), default=BillStatus.unpaid, nullable=False, index=True
    )
    issue_date: Mapped[date] = mapped_column(Date, nullable=False, index=True)
    due_date: Mapped[date] = mapped_column(Date, nullable=False, index=True)
    paid_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    notes: Mapped[str | None] = mapped_column(String(255), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False
    )

    customer: Mapped[Customer] = relationship(back_populates="bills")
    connection: Mapped[ElectricityConnection] = relationship(back_populates="bills")
    meter_reading: Mapped[MeterReading | None] = relationship(back_populates="bills")
    tariff_plan: Mapped[TariffPlan] = relationship()
    line_items: Mapped[list[BillLineItem]] = relationship(
        back_populates="bill", cascade="all, delete-orphan", order_by="BillLineItem.id"
    )
    adjustments: Mapped[list[BillAdjustment]] = relationship(
        back_populates="bill", cascade="all, delete-orphan", order_by="BillAdjustment.created_at.desc()"
    )
    allocations: Mapped[list[PaymentAllocation]] = relationship(back_populates="bill")

    __table_args__ = (
        Index(
            "uq_active_bill_connection_period",
            "connection_id",
            "billing_period",
            unique=True,
            postgresql_where=text("status != 'void'"),
            sqlite_where=text("status != 'void'"),
        ),
    )


class BillLineItem(Base):
    __tablename__ = "bill_line_items"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    bill_id: Mapped[int] = mapped_column(
        ForeignKey("bills.id", ondelete="CASCADE"), nullable=False, index=True
    )
    line_type: Mapped[BillLineType] = mapped_column(_enum_col(BillLineType), nullable=False)
    description: Mapped[str] = mapped_column(String(200), nullable=False)
    quantity: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    unit_rate: Mapped[Decimal] = mapped_column(Numeric(10, 4), nullable=False)
    amount: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)

    bill: Mapped[Bill] = relationship(back_populates="line_items")


class BillAdjustment(Base):
    __tablename__ = "bill_adjustments"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    bill_id: Mapped[int] = mapped_column(
        ForeignKey("bills.id", ondelete="CASCADE"), nullable=False, index=True
    )
    adjustment_type: Mapped[BillAdjustmentType] = mapped_column(
        _enum_col(BillAdjustmentType), nullable=False
    )
    amount: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    reason: Mapped[str] = mapped_column(String(255), nullable=False)
    created_by_user_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)

    bill: Mapped[Bill] = relationship(back_populates="adjustments")


class Payment(Base):
    __tablename__ = "payments"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    receipt_number: Mapped[str] = mapped_column(String(40), unique=True, index=True, nullable=False)
    customer_id: Mapped[int] = mapped_column(
        ForeignKey("customers.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    amount: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    allocated_amount: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    unapplied_credit: Mapped[Decimal] = mapped_column(
        Numeric(12, 2), default=Decimal("0.00"), nullable=False
    )
    payment_method: Mapped[PaymentMethod] = mapped_column(_enum_col(PaymentMethod), nullable=False)
    status: Mapped[PaymentStatus] = mapped_column(
        _enum_col(PaymentStatus), default=PaymentStatus.completed, nullable=False, index=True
    )
    idempotency_key: Mapped[str | None] = mapped_column(String(128), nullable=True, index=True)
    reference_number: Mapped[str | None] = mapped_column(String(100), nullable=True, index=True)
    recorded_by: Mapped[str] = mapped_column(String(100), default="Billing Desk", nullable=False)
    notes: Mapped[str | None] = mapped_column(String(255), nullable=True)
    paid_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, nullable=False, index=True
    )
    reversed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    reversed_by_user_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    reversal_reason: Mapped[str | None] = mapped_column(String(255), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)

    customer: Mapped[Customer] = relationship(back_populates="payments")
    allocations: Mapped[list[PaymentAllocation]] = relationship(
        back_populates="payment", cascade="all, delete-orphan"
    )


class PaymentAllocation(Base):
    __tablename__ = "payment_allocations"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    payment_id: Mapped[int] = mapped_column(
        ForeignKey("payments.id", ondelete="CASCADE"), nullable=False, index=True
    )
    bill_id: Mapped[int] = mapped_column(
        ForeignKey("bills.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    allocated_amount: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)

    payment: Mapped[Payment] = relationship(back_populates="allocations")
    bill: Mapped[Bill] = relationship(back_populates="allocations")


class ReconciliationBatch(Base):
    __tablename__ = "reconciliation_batches"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    batch_code: Mapped[str] = mapped_column(String(40), unique=True, index=True, nullable=False)
    period_start: Mapped[date] = mapped_column(Date, nullable=False)
    period_end: Mapped[date] = mapped_column(Date, nullable=False)
    total_collected: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    total_reversed: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    net_settled: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    payment_count: Mapped[int] = mapped_column(Integer, nullable=False)
    notes: Mapped[str | None] = mapped_column(String(255), nullable=True)
    reconciled_by_user_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)


class AnomalyAlert(Base):
    __tablename__ = "anomaly_alerts"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    connection_id: Mapped[int] = mapped_column(
        ForeignKey("electricity_connections.id", ondelete="CASCADE"), nullable=False, index=True
    )
    meter_id: Mapped[int | None] = mapped_column(
        ForeignKey("meters.id", ondelete="SET NULL"), nullable=True, index=True
    )
    billing_period: Mapped[str | None] = mapped_column(String(7), nullable=True, index=True)
    detection_method: Mapped[AnomalyMethod] = mapped_column(_enum_col(AnomalyMethod), nullable=False)
    severity: Mapped[AnomalySeverity] = mapped_column(_enum_col(AnomalySeverity), nullable=False, index=True)
    anomaly_score: Mapped[Decimal] = mapped_column(Numeric(6, 4), nullable=False)
    expected_kwh: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    actual_kwh: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    deviation_percent: Mapped[Decimal] = mapped_column(Numeric(7, 2), nullable=False)
    summary: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[AnomalyStatus] = mapped_column(
        _enum_col(AnomalyStatus), default=AnomalyStatus.open, nullable=False, index=True
    )
    linked_work_order_id: Mapped[int | None] = mapped_column(
        ForeignKey("field_work_orders.id", ondelete="SET NULL"), nullable=True
    )
    reviewed_by_user_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    resolution_notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    detected_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    connection: Mapped[ElectricityConnection] = relationship(back_populates="anomalies")
    meter: Mapped[Meter | None] = relationship()
    work_order: Mapped[FieldWorkOrder | None] = relationship(foreign_keys=[linked_work_order_id])


class FieldWorkOrder(Base):
    __tablename__ = "field_work_orders"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    work_order_number: Mapped[str] = mapped_column(String(40), unique=True, index=True, nullable=False)
    customer_id: Mapped[int] = mapped_column(
        ForeignKey("customers.id", ondelete="CASCADE"), nullable=False, index=True
    )
    connection_id: Mapped[int | None] = mapped_column(
        ForeignKey("electricity_connections.id", ondelete="SET NULL"), nullable=True, index=True
    )
    meter_id: Mapped[int | None] = mapped_column(
        ForeignKey("meters.id", ondelete="SET NULL"), nullable=True
    )
    assigned_technician_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True
    )
    request_type: Mapped[WorkOrderType] = mapped_column(_enum_col(WorkOrderType), nullable=False)
    priority: Mapped[WorkOrderPriority] = mapped_column(
        _enum_col(WorkOrderPriority), default=WorkOrderPriority.medium, nullable=False
    )
    status: Mapped[WorkOrderStatus] = mapped_column(
        _enum_col(WorkOrderStatus), default=WorkOrderStatus.open, nullable=False, index=True
    )
    title: Mapped[str] = mapped_column(String(160), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    source: Mapped[str] = mapped_column(String(40), default="admin", nullable=False)
    inspection_notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    photo_urls: Mapped[list[str]] = mapped_column(JSON, default=list, nullable=False)
    scheduled_for: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_by_user_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False
    )

    customer: Mapped[Customer] = relationship(back_populates="work_orders")
    connection: Mapped[ElectricityConnection | None] = relationship(back_populates="work_orders")
    meter: Mapped[Meter | None] = relationship()
    assigned_technician: Mapped[User | None] = relationship(foreign_keys=[assigned_technician_id])


class BillingJob(Base):
    __tablename__ = "billing_jobs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    job_code: Mapped[str] = mapped_column(String(40), unique=True, index=True, nullable=False)
    billing_period: Mapped[str] = mapped_column(String(7), nullable=False, index=True)
    status: Mapped[BillingJobStatus] = mapped_column(
        _enum_col(BillingJobStatus), default=BillingJobStatus.queued, nullable=False, index=True
    )
    total_items: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    processed_items: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    succeeded_items: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    failed_items: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    total_billed_amount: Mapped[Decimal] = mapped_column(
        Numeric(12, 2), default=Decimal("0.00"), nullable=False
    )
    failed_reading_ids: Mapped[list[int]] = mapped_column(JSON, default=list, nullable=False)
    error_summary: Mapped[list[str]] = mapped_column(JSON, default=list, nullable=False)
    triggered_by_user_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)


class MeterReadingPlausibility(Base):
    """Result of the IS-U style plausibility check for one meter reading."""

    __tablename__ = "meter_reading_plausibility"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    meter_reading_id: Mapped[int] = mapped_column(
        ForeignKey("meter_readings.id", ondelete="CASCADE"), nullable=False, unique=True
    )
    connection_id: Mapped[int] = mapped_column(
        ForeignKey("electricity_connections.id", ondelete="CASCADE"), nullable=False, index=True
    )
    status: Mapped[PlausibilityStatus] = mapped_column(
        _enum_col(PlausibilityStatus, length=20), nullable=False, index=True
    )
    days_since_last_reading: Mapped[int | None] = mapped_column(Integer, nullable=True)
    avg_daily_kwh: Mapped[Decimal | None] = mapped_column(Numeric(12, 3), nullable=True)
    expected_kwh: Mapped[Decimal | None] = mapped_column(Numeric(12, 2), nullable=True)
    lower_limit_kwh: Mapped[Decimal | None] = mapped_column(Numeric(12, 2), nullable=True)
    upper_limit_kwh: Mapped[Decimal | None] = mapped_column(Numeric(12, 2), nullable=True)
    actual_kwh: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    deviation_percent: Mapped[Decimal | None] = mapped_column(Numeric(9, 2), nullable=True)
    reason: Mapped[str] = mapped_column(String(255), nullable=False)
    original_reading_kwh: Mapped[Decimal | None] = mapped_column(Numeric(12, 2), nullable=True)
    resolution_note: Mapped[str | None] = mapped_column(String(255), nullable=True)
    resolved_by_user_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    checked_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)

    meter_reading: Mapped[MeterReading] = relationship()


class DunningNotice(Base):
    """One dunning notice per overdue bill and dunning level (FI-CA dunning history)."""

    __tablename__ = "dunning_notices"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    notice_number: Mapped[str] = mapped_column(String(40), unique=True, index=True, nullable=False)
    bill_id: Mapped[int] = mapped_column(
        ForeignKey("bills.id", ondelete="CASCADE"), nullable=False, index=True
    )
    customer_id: Mapped[int] = mapped_column(
        ForeignKey("customers.id", ondelete="CASCADE"), nullable=False, index=True
    )
    connection_id: Mapped[int] = mapped_column(
        ForeignKey("electricity_connections.id", ondelete="CASCADE"), nullable=False, index=True
    )
    dunning_level: Mapped[int] = mapped_column(Integer, nullable=False, index=True)
    level_label: Mapped[str] = mapped_column(String(40), nullable=False)
    days_overdue: Mapped[int] = mapped_column(Integer, nullable=False)
    amount_due: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    status: Mapped[DunningNoticeStatus] = mapped_column(
        _enum_col(DunningNoticeStatus, length=20),
        default=DunningNoticeStatus.issued,
        nullable=False,
        index=True,
    )
    work_order_id: Mapped[int | None] = mapped_column(
        ForeignKey("field_work_orders.id", ondelete="SET NULL"), nullable=True
    )
    run_reference: Mapped[str] = mapped_column(String(40), nullable=False, index=True)
    issued_by_email: Mapped[str | None] = mapped_column(String(180), nullable=True)
    issued_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    cleared_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    bill: Mapped[Bill] = relationship()
    customer: Mapped[Customer] = relationship()
    connection: Mapped[ElectricityConnection] = relationship()

    __table_args__ = (
        UniqueConstraint("bill_id", "dunning_level", name="uq_dunning_bill_level"),
    )


class SapIsuObjectLink(Base):
    """Cross-reference between a local record and the SAP IS-U object created for it."""

    __tablename__ = "sap_isu_object_links"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    local_entity_type: Mapped[str] = mapped_column(String(40), nullable=False, index=True)
    local_entity_id: Mapped[int] = mapped_column(Integer, nullable=False, index=True)
    sap_object_type: Mapped[str] = mapped_column(String(40), nullable=False, index=True)
    sap_key: Mapped[str] = mapped_column(String(60), nullable=False, index=True)
    last_synced_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)

    __table_args__ = (
        UniqueConstraint(
            "local_entity_type",
            "local_entity_id",
            "sap_object_type",
            name="uq_sap_isu_link_local_object",
        ),
    )


class SapIsuSyncJob(Base):
    """Outbox entry: one local record (and operation) to push to SAP IS-U."""

    __tablename__ = "sap_isu_sync_jobs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    entity_type: Mapped[str] = mapped_column(String(40), nullable=False, index=True)
    entity_id: Mapped[int] = mapped_column(Integer, nullable=False, index=True)
    operation: Mapped[str] = mapped_column(String(20), default="upsert", nullable=False)
    payload: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    status: Mapped[SapIsuSyncStatus] = mapped_column(
        _enum_col(SapIsuSyncStatus, length=20),
        default=SapIsuSyncStatus.pending,
        nullable=False,
        index=True,
    )
    attempts: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    next_attempt_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, nullable=False, index=True
    )
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    sap_key: Mapped[str | None] = mapped_column(String(60), nullable=True)
    requested_by: Mapped[str | None] = mapped_column(String(180), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False
    )
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
