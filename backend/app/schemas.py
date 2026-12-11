from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Any, Generic, Literal, TypeVar

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.models import (
    AnomalyMethod,
    AnomalySeverity,
    AnomalyStatus,
    BillAdjustmentType,
    BillLineType,
    BillStatus,
    BillingJobStatus,
    ConnectionEventType,
    ConnectionStatus,
    ConnectionType,
    CustomerStatus,
    DunningNoticeStatus,
    MeterReadingReason,
    MeterStatus,
    MeterType,
    PaymentMethod,
    PaymentStatus,
    PlausibilityStatus,
    ReadingSource,
    SapIsuSyncStatus,
    TariffBillingModel,
    TelemetrySource,
    UserRole,
    WorkOrderPriority,
    WorkOrderStatus,
    WorkOrderType,
)

T = TypeVar("T")


class PaginatedResponse(BaseModel, Generic[T]):
    items: list[T]
    total: int
    page: int
    page_size: int
    total_pages: int


# ---------------- Auth & RBAC Schemas ----------------

class LoginRequest(BaseModel):
    email: str
    password: str


class UserCreate(BaseModel):
    email: str = Field(min_length=5, max_length=180)
    full_name: str = Field(min_length=2, max_length=160)
    password: str = Field(min_length=8, max_length=128)
    role: UserRole
    customer_id: int | None = None


class UserUpdate(BaseModel):
    full_name: str | None = Field(default=None, min_length=2, max_length=160)
    role: UserRole | None = None
    is_active: bool | None = None
    password: str | None = Field(default=None, min_length=8, max_length=128)


class UserOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    email: str
    full_name: str
    role: UserRole
    customer_id: int | None
    is_active: bool
    created_at: datetime
    last_login_at: datetime | None


class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    user: UserOut


# ---------------- Audit Log Schemas ----------------

class AuditLogOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    actor_user_id: int | None
    actor_email: str
    actor_role: str
    action: str
    entity_type: str
    entity_id: int | None
    entity_ref: str | None
    customer_id: int | None
    summary: str
    before_state: dict[str, Any] | None
    after_state: dict[str, Any] | None
    ip_address: str | None
    created_at: datetime


# ---------------- Customer Schemas ----------------

class CustomerCreate(BaseModel):
    full_name: str = Field(min_length=2, max_length=160)
    email: str = Field(min_length=5, max_length=180)
    phone: str = Field(min_length=5, max_length=32)
    national_id: str | None = Field(default=None, max_length=64)
    address: str = Field(min_length=4, max_length=255)
    city: str = Field(min_length=2, max_length=100)
    postal_code: str = Field(min_length=2, max_length=20)
    notes: str | None = None

    @field_validator("email")
    @classmethod
    def normalize_email(cls, v: str) -> str:
        v = v.strip().lower()
        if "@" not in v or "." not in v.split("@")[-1]:
            raise ValueError("Invalid email address")
        return v


class CustomerUpdate(BaseModel):
    full_name: str | None = Field(default=None, min_length=2, max_length=160)
    email: str | None = Field(default=None, min_length=5, max_length=180)
    phone: str | None = Field(default=None, min_length=5, max_length=32)
    national_id: str | None = Field(default=None, max_length=64)
    address: str | None = Field(default=None, min_length=4, max_length=255)
    city: str | None = Field(default=None, min_length=2, max_length=100)
    postal_code: str | None = Field(default=None, min_length=2, max_length=20)
    account_status: CustomerStatus | None = None
    notes: str | None = None


class CustomerOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    customer_code: str
    full_name: str
    email: str
    phone: str
    national_id: str | None
    address: str
    city: str
    postal_code: str
    account_status: CustomerStatus
    credit_balance: Decimal
    notes: str | None
    created_at: datetime
    updated_at: datetime
    outstanding_balance: Decimal = Decimal("0.00")
    total_billed: Decimal = Decimal("0.00")
    total_paid: Decimal = Decimal("0.00")
    connections_count: int = 0
    active_connections_count: int = 0


# ---------------- Tariff Schemas ----------------

class TariffSlabInput(BaseModel):
    tier_order: int = Field(ge=1)
    min_kwh: Decimal = Field(ge=0)
    max_kwh: Decimal | None = Field(default=None, gt=0)
    rate_per_kwh: Decimal = Field(ge=0)


class TariffSlabOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    tier_order: int
    min_kwh: Decimal
    max_kwh: Decimal | None
    rate_per_kwh: Decimal


class TariffPlanCreate(BaseModel):
    code: str = Field(min_length=2, max_length=32)
    name: str = Field(min_length=3, max_length=140)
    connection_type: ConnectionType
    billing_model: TariffBillingModel = TariffBillingModel.tiered
    fixed_monthly_charge: Decimal = Field(ge=0)
    fuel_adjustment_per_kwh: Decimal = Field(default=Decimal("0.0000"), ge=0)
    peak_rate_per_kwh: Decimal | None = Field(default=None, ge=0)
    off_peak_rate_per_kwh: Decimal | None = Field(default=None, ge=0)
    demand_charge_per_kw: Decimal = Field(default=Decimal("0.00"), ge=0)
    seasonal_multiplier: Decimal = Field(default=Decimal("1.000"), gt=0)
    subsidy_percent: Decimal = Field(default=Decimal("0.00"), ge=0, le=100)
    subsidy_max_kwh: Decimal | None = Field(default=None, gt=0)
    tax_rate_percent: Decimal = Field(default=Decimal("0.00"), ge=0, le=100)
    late_fee_percent: Decimal = Field(default=Decimal("2.00"), ge=0, le=50)
    reconnection_fee: Decimal = Field(default=Decimal("25.00"), ge=0)
    effective_from: date | None = None
    effective_to: date | None = None
    is_active: bool = True
    is_default: bool = False
    description: str | None = None
    slabs: list[TariffSlabInput] = Field(min_length=1)


class TariffPlanUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=3, max_length=140)
    billing_model: TariffBillingModel | None = None
    fixed_monthly_charge: Decimal | None = Field(default=None, ge=0)
    fuel_adjustment_per_kwh: Decimal | None = Field(default=None, ge=0)
    peak_rate_per_kwh: Decimal | None = Field(default=None, ge=0)
    off_peak_rate_per_kwh: Decimal | None = Field(default=None, ge=0)
    demand_charge_per_kw: Decimal | None = Field(default=None, ge=0)
    seasonal_multiplier: Decimal | None = Field(default=None, gt=0)
    subsidy_percent: Decimal | None = Field(default=None, ge=0, le=100)
    subsidy_max_kwh: Decimal | None = Field(default=None, gt=0)
    tax_rate_percent: Decimal | None = Field(default=None, ge=0, le=100)
    late_fee_percent: Decimal | None = Field(default=None, ge=0, le=50)
    reconnection_fee: Decimal | None = Field(default=None, ge=0)
    effective_to: date | None = None
    is_active: bool | None = None
    is_default: bool | None = None
    description: str | None = None
    slabs: list[TariffSlabInput] | None = None


class TariffPlanOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    code: str
    version: int
    parent_tariff_id: int | None
    name: str
    connection_type: ConnectionType
    billing_model: TariffBillingModel
    fixed_monthly_charge: Decimal
    fuel_adjustment_per_kwh: Decimal
    peak_rate_per_kwh: Decimal | None
    off_peak_rate_per_kwh: Decimal | None
    demand_charge_per_kw: Decimal
    seasonal_multiplier: Decimal
    subsidy_percent: Decimal
    subsidy_max_kwh: Decimal | None
    tax_rate_percent: Decimal
    late_fee_percent: Decimal
    reconnection_fee: Decimal
    effective_from: date
    effective_to: date | None
    is_active: bool
    is_default: bool
    description: str | None
    created_at: datetime
    slabs: list[TariffSlabOut] = []


# ---------------- Connection Schemas ----------------

class ConnectionCreate(BaseModel):
    customer_id: int
    connection_type: ConnectionType
    tariff_plan_id: int | None = None
    service_address: str = Field(min_length=4, max_length=255)
    feeder_zone: str = Field(default="Central Substation - Feeder 01", min_length=2, max_length=100)
    sanctioned_load_kw: Decimal = Field(default=Decimal("5.00"), gt=0)
    status: ConnectionStatus = ConnectionStatus.active


class ConnectionActionRequest(BaseModel):
    reason: str = Field(min_length=2, max_length=255)
    notes: str | None = None
    apply_reconnection_fee: bool = True


class ConnectionTariffChangeRequest(BaseModel):
    tariff_plan_id: int
    notes: str | None = None


class ConnectionEventOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    connection_id: int
    event_type: ConnectionEventType
    previous_status: str | None
    new_status: str | None
    reason: str | None
    notes: str | None
    actor_email: str | None = None
    occurred_at: datetime


class ConnectionOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    account_number: str
    customer_id: int
    customer_code: str | None = None
    customer_name: str | None = None
    tariff_plan_id: int
    tariff_code: str | None = None
    tariff_name: str | None = None
    connection_type: ConnectionType
    service_address: str
    feeder_zone: str
    sanctioned_load_kw: Decimal
    status: ConnectionStatus
    pending_reconnection_fee: Decimal
    connected_at: datetime | None
    disconnected_at: datetime | None
    reconnected_at: datetime | None
    disconnection_reason: str | None
    created_at: datetime
    updated_at: datetime
    active_meter_id: int | None = None
    active_meter_serial: str | None = None
    active_meter_last_reading: Decimal | None = None


class ConnectionDetailOut(ConnectionOut):
    events: list[ConnectionEventOut] = []


# ---------------- Meter & Reading Schemas ----------------

class MeterCreate(BaseModel):
    meter_serial: str | None = Field(default=None, max_length=64)
    connection_id: int | None = None
    meter_type: MeterType = MeterType.single_phase
    manufacturer: str = Field(default="Schneider Electric", max_length=100)
    model_number: str = Field(default="iEM3155", max_length=100)
    multiplier: Decimal = Field(default=Decimal("1.00"), gt=0)
    initial_reading_kwh: Decimal = Field(default=Decimal("0.00"), ge=0)


class MeterAssignRequest(BaseModel):
    connection_id: int
    replace_existing: bool = False
    reason: str | None = None


class MeterOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    meter_serial: str
    connection_id: int | None
    connection_account_number: str | None = None
    customer_name: str | None = None
    meter_type: MeterType
    manufacturer: str
    model_number: str
    multiplier: Decimal
    initial_reading_kwh: Decimal
    last_reading_kwh: Decimal
    status: MeterStatus
    installed_at: datetime | None
    removed_at: datetime | None
    last_telemetry_at: datetime | None = None
    created_at: datetime


class MeterReadingCreate(BaseModel):
    meter_id: int
    billing_period: str = Field(pattern=r"^\d{4}-(0[1-9]|1[0-2])$")
    reading_date: date
    current_reading_kwh: Decimal = Field(ge=0)
    peak_kwh: Decimal | None = Field(default=None, ge=0)
    off_peak_kwh: Decimal | None = Field(default=None, ge=0)
    peak_demand_kw: Decimal | None = Field(default=None, ge=0)
    reading_source: ReadingSource = ReadingSource.manual
    recorded_by: str = Field(default="Field Operator", max_length=100)
    notes: str | None = Field(default=None, max_length=255)


class MeterReadingOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    meter_id: int
    meter_serial: str | None = None
    connection_id: int
    connection_account_number: str | None = None
    customer_id: int | None = None
    customer_name: str | None = None
    connection_type: ConnectionType | None = None
    billing_period: str
    reading_date: date
    previous_reading_kwh: Decimal
    current_reading_kwh: Decimal
    multiplier: Decimal
    consumption_kwh: Decimal
    peak_kwh: Decimal | None = None
    off_peak_kwh: Decimal | None = None
    peak_demand_kw: Decimal | None = None
    is_estimated: bool = False
    reading_source: ReadingSource
    reading_reason: MeterReadingReason = MeterReadingReason.periodic
    plausibility_status: PlausibilityStatus | None = None
    plausibility_reason: str | None = None
    recorded_by: str
    notes: str | None
    is_billed: bool
    created_at: datetime


# ---------------- Smart Meter Telemetry & Simulator Schemas ----------------

class TelemetryIngestItem(BaseModel):
    meter_serial: str
    recorded_at: datetime
    register_kwh: Decimal = Field(ge=0)
    demand_kw: Decimal = Field(default=Decimal("0.00"), ge=0)
    voltage_v: Decimal = Field(default=Decimal("230.00"), gt=0)
    power_factor: Decimal = Field(default=Decimal("0.980"), gt=0, le=1)
    source: TelemetrySource = TelemetrySource.iot_push


class TelemetryBatchRequest(BaseModel):
    readings: list[TelemetryIngestItem] = Field(min_length=1, max_length=500)


class TelemetryOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    meter_id: int
    meter_serial: str | None = None
    connection_id: int
    recorded_at: datetime
    register_kwh: Decimal
    interval_kwh: Decimal
    demand_kw: Decimal
    voltage_v: Decimal
    power_factor: Decimal
    is_peak_hour: bool
    gap_detected: bool
    source: TelemetrySource


class TelemetrySimulateRequest(BaseModel):
    hours: int = Field(default=48, ge=1, le=720)
    meter_id: int | None = None
    inject_drop_anomaly: bool = False


class TelemetryRollupRequest(BaseModel):
    billing_period: str = Field(pattern=r"^\d{4}-(0[1-9]|1[0-2])$")
    meter_id: int | None = None


class ConsumptionBucketOut(BaseModel):
    bucket: str
    kwh: Decimal
    peak_demand_kw: Decimal
    avg_voltage_v: Decimal
    points: int


class MissingTelemetryOut(BaseModel):
    meter_id: int
    meter_serial: str
    connection_id: int
    connection_account_number: str
    customer_name: str
    last_telemetry_at: datetime | None
    hours_since_last: float | None
    status: str


# ---------------- Anomaly Detection Schemas ----------------

class AnomalyAlertOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    connection_id: int
    connection_account_number: str | None = None
    customer_id: int | None = None
    customer_name: str | None = None
    feeder_zone: str | None = None
    meter_id: int | None
    meter_serial: str | None = None
    billing_period: str | None
    detection_method: AnomalyMethod
    severity: AnomalySeverity
    anomaly_score: Decimal
    expected_kwh: Decimal
    actual_kwh: Decimal
    deviation_percent: Decimal
    summary: str
    status: AnomalyStatus
    linked_work_order_id: int | None
    resolution_notes: str | None
    detected_at: datetime
    resolved_at: datetime | None


class AnomalyUpdateRequest(BaseModel):
    status: AnomalyStatus
    resolution_notes: str | None = None


class AnomalyScanResponse(BaseModel):
    scanned_connections: int
    new_alerts_created: int
    total_open_alerts: int


# ---------------- Field Work Orders Schemas ----------------

class WorkOrderCreate(BaseModel):
    customer_id: int
    connection_id: int | None = None
    meter_id: int | None = None
    assigned_technician_id: int | None = None
    request_type: WorkOrderType
    priority: WorkOrderPriority = WorkOrderPriority.medium
    title: str = Field(min_length=3, max_length=160)
    description: str = Field(min_length=4)
    scheduled_for: datetime | None = None


class WorkOrderUpdate(BaseModel):
    assigned_technician_id: int | None = None
    priority: WorkOrderPriority | None = None
    status: WorkOrderStatus | None = None
    inspection_notes: str | None = None
    photo_urls: list[str] | None = None
    scheduled_for: datetime | None = None


class WorkOrderOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    work_order_number: str
    customer_id: int
    customer_name: str | None = None
    customer_code: str | None = None
    connection_id: int | None
    connection_account_number: str | None = None
    service_address: str | None = None
    meter_id: int | None
    meter_serial: str | None = None
    assigned_technician_id: int | None
    assigned_technician_name: str | None = None
    request_type: WorkOrderType
    priority: WorkOrderPriority
    status: WorkOrderStatus
    title: str
    description: str
    source: str
    inspection_notes: str | None
    photo_urls: list[str]
    scheduled_for: datetime | None
    started_at: datetime | None
    completed_at: datetime | None
    created_at: datetime
    updated_at: datetime


# ---------------- Billing & Invoice Schemas ----------------

class BillLineItemOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    line_type: BillLineType
    description: str
    quantity: Decimal
    unit_rate: Decimal
    amount: Decimal


class BillAdjustmentCreate(BaseModel):
    adjustment_type: BillAdjustmentType
    amount: Decimal = Field(gt=0)
    reason: str = Field(min_length=3, max_length=255)


class BillAdjustmentOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    bill_id: int
    adjustment_type: BillAdjustmentType
    amount: Decimal
    reason: str
    created_at: datetime


class GenerateBillRequest(BaseModel):
    meter_reading_id: int
    issue_date: date | None = None
    due_days: int = Field(default=15, ge=1, le=90)
    extra_charge_amount: Decimal = Field(default=Decimal("0.00"), ge=0)
    extra_charge_description: str | None = Field(default=None, max_length=160)
    notes: str | None = Field(default=None, max_length=255)


class GenerateEstimatedBillsRequest(BaseModel):
    billing_period: str = Field(pattern=r"^\d{4}-(0[1-9]|1[0-2])$")
    connection_id: int | None = None
    issue_date: date | None = None
    due_days: int = Field(default=15, ge=1, le=90)


class GenerateBillingCycleRequest(BaseModel):
    billing_period: str = Field(pattern=r"^\d{4}-(0[1-9]|1[0-2])$")
    issue_date: date | None = None
    due_days: int = Field(default=15, ge=1, le=90)


class GenerateBillingCycleResponse(BaseModel):
    billing_period: str
    generated_count: int
    skipped_count: int
    total_billed_amount: Decimal
    generated_bill_ids: list[int]
    errors: list[str]


class BillingJobOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    job_code: str
    billing_period: str
    status: BillingJobStatus
    total_items: int
    processed_items: int
    succeeded_items: int
    failed_items: int
    total_billed_amount: Decimal
    failed_reading_ids: list[int]
    error_summary: list[str]
    started_at: datetime | None
    completed_at: datetime | None
    created_at: datetime


class BillOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    invoice_number: str
    customer_id: int
    customer_code: str | None = None
    customer_name: str | None = None
    connection_id: int
    connection_account_number: str | None = None
    connection_type: ConnectionType | None = None
    meter_reading_id: int | None
    meter_serial: str | None = None
    tariff_plan_id: int
    tariff_name: str | None = None
    billing_period: str
    previous_reading_kwh: Decimal
    current_reading_kwh: Decimal
    consumption_kwh: Decimal
    energy_charge: Decimal
    fixed_charge: Decimal
    demand_charge: Decimal = Decimal("0.00")
    fuel_adjustment_charge: Decimal
    additional_charges: Decimal
    subsidy_discount: Decimal = Decimal("0.00")
    adjustment_amount: Decimal = Decimal("0.00")
    subtotal: Decimal
    tax_rate_percent: Decimal
    tax_amount: Decimal
    total_amount: Decimal
    credit_applied: Decimal
    amount_paid: Decimal
    balance_due: Decimal
    is_estimated: bool = False
    status: BillStatus
    issue_date: date
    due_date: date
    paid_at: datetime | None
    notes: str | None
    created_at: datetime
    line_items: list[BillLineItemOut] = []
    adjustments: list[BillAdjustmentOut] = []


class InvoiceDocumentOut(BaseModel):
    utility_name: str
    utility_tax_id: str
    utility_address: str
    bill: BillOut
    customer: CustomerOut
    connection: ConnectionOut


# ---------------- Payment & Reconciliation Schemas ----------------

class PaymentCreate(BaseModel):
    customer_id: int
    amount: Decimal = Field(gt=0)
    payment_method: PaymentMethod = PaymentMethod.bank_transfer
    bill_id: int | None = None
    allocate_excess_to_account: bool = True
    idempotency_key: str | None = Field(default=None, max_length=128)
    reference_number: str | None = Field(default=None, max_length=100)
    recorded_by: str = Field(default="Billing Desk", max_length=100)
    notes: str | None = Field(default=None, max_length=255)


class PaymentReverseRequest(BaseModel):
    reason: str = Field(min_length=3, max_length=255)
    refund: bool = False


class PaymentAllocationOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    bill_id: int
    invoice_number: str | None = None
    billing_period: str | None = None
    allocated_amount: Decimal


class PaymentOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    receipt_number: str
    customer_id: int
    customer_code: str | None = None
    customer_name: str | None = None
    amount: Decimal
    allocated_amount: Decimal
    unapplied_credit: Decimal
    payment_method: PaymentMethod
    status: PaymentStatus = PaymentStatus.completed
    idempotency_key: str | None = None
    reference_number: str | None
    recorded_by: str
    notes: str | None
    paid_at: datetime
    reversed_at: datetime | None = None
    reversal_reason: str | None = None
    allocations: list[PaymentAllocationOut] = []


class PaymentReceiptOut(BaseModel):
    utility_name: str
    utility_tax_id: str
    utility_address: str
    payment: PaymentOut
    customer: CustomerOut
    remaining_outstanding_balance: Decimal


class ReconciliationMethodSummary(BaseModel):
    payment_method: PaymentMethod
    payment_count: int
    gross_collected: Decimal
    reversed_amount: Decimal
    net_amount: Decimal


class ReconciliationBatchCreate(BaseModel):
    period_start: date
    period_end: date
    notes: str | None = None


class ReconciliationBatchOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    batch_code: str
    period_start: date
    period_end: date
    total_collected: Decimal
    total_reversed: Decimal
    net_settled: Decimal
    payment_count: int
    notes: str | None
    created_at: datetime


class ReconciliationReportOut(BaseModel):
    period_start: date
    period_end: date
    total_collected: Decimal
    total_reversed: Decimal
    net_settled: Decimal
    completed_count: int
    reversed_count: int
    by_method: list[ReconciliationMethodSummary]
    recent_batches: list[ReconciliationBatchOut]


# ---------------- Dashboard Analytics Schemas ----------------

class ConnectionTypeMetric(BaseModel):
    connection_type: ConnectionType
    connections_count: int
    consumption_kwh: Decimal
    billed_amount: Decimal
    collected_amount: Decimal


class DashboardSummaryOut(BaseModel):
    total_customers: int
    active_customers: int
    total_connections: int
    active_connections: int
    disconnected_connections: int
    total_meters: int
    active_meters: int
    faulty_meters: int
    unbilled_readings_count: int
    total_consumption_kwh: Decimal
    total_billed_amount: Decimal
    total_collected_amount: Decimal
    total_outstanding_balance: Decimal
    overdue_bills_count: int
    overdue_amount: Decimal
    collection_rate_percent: Decimal
    open_anomaly_alerts: int
    pending_work_orders: int
    feeder_zones: list[str]
    by_connection_type: list[ConnectionTypeMetric]
    recent_billing_periods: list[dict[str, object]]


class CustomerAccountSummaryOut(BaseModel):
    customer: CustomerOut
    connections: list[ConnectionOut]
    meters: list[MeterOut]
    bills: list[BillOut]
    payments: list[PaymentOut]
    work_orders: list[WorkOrderOut] = []
    anomalies: list[AnomalyAlertOut] = []
    audit_logs: list[AuditLogOut] = []


# --- System / database administration ---------------------------------------------------


class DatabaseMigrationStatus(BaseModel):
    current_revision: str | None = None
    head_revision: str | None = None
    at_head: bool | None = None
    note: str | None = None


class DatabaseInfoOut(BaseModel):
    mode: str  # "online" | "local" | "local-sqlite-fallback"
    source: str
    backend: str
    driver: str
    display_url: str  # password always masked
    sslmode: str | None = None
    online_configured: bool
    local_fallback_enabled: bool
    fallback_reason: str | None = None
    server_version: str | None = None
    migrations: DatabaseMigrationStatus | None = None
    pool: dict[str, Any] | None = None


class DatabaseTestRequest(BaseModel):
    """Either `url`, or `host` + `name` + `user` (+ `password`). Nothing here is stored.

    Deliberately no length/format constraints on `url` and `password`: a validation error
    would echo the raw input (and so the password) back in the 422 response.
    """

    url: str | None = Field(default=None, repr=False)  # repr=False: keep it out of logs
    engine: str = "postgresql"
    host: str | None = None
    port: int | None = Field(default=None, ge=1, le=65535)
    name: str | None = None
    user: str | None = None
    password: str | None = Field(default=None, repr=False)
    sslmode: str | None = "require"
    connect_timeout: int = Field(default=5, ge=1, le=15)


class DatabaseTestResult(BaseModel):
    ok: bool
    backend: str | None = None
    display_url: str | None = None  # password masked
    server_version: str | None = None
    latency_ms: int | None = None
    error: str | None = None  # password masked
    message: str


# ---------------- SAP IS-U Integration & IS-U Style Process Schemas ----------------

class SapIsuStatusOut(BaseModel):
    enabled: bool
    configured_mode: str
    effective_mode: str
    fallback_reason: str | None = None
    base_url_host: str | None = None
    sap_client: str | None = None
    company_code: str | None = None
    division: str
    credentials_configured: bool
    verify_ssl: bool
    timeout_seconds: float
    queue_counts: dict[str, int]
    last_successful_sync_at: datetime | None = None
    last_error: str | None = None
    link_count: int
    connection_probe: dict[str, Any] | None = None


class SapIsuLinkOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    local_entity_type: str
    local_entity_id: int
    sap_object_type: str
    sap_key: str
    last_synced_at: datetime
    created_at: datetime


class SapIsuSyncJobOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    entity_type: str
    entity_id: int
    operation: str
    payload: dict[str, Any] | None = None
    status: SapIsuSyncStatus
    attempts: int
    next_attempt_at: datetime
    last_error: str | None = None
    sap_key: str | None = None
    requested_by: str | None = None
    created_at: datetime
    updated_at: datetime
    completed_at: datetime | None = None


class SapIsuProcessResultOut(BaseModel):
    processed: int
    succeeded: int
    failed: int
    dead: int
    waiting: int
    effective_mode: str
    job_ids: list[int]


class SapIsuSyncRequestOut(BaseModel):
    job: SapIsuSyncJobOut
    queued_job_ids: list[int]
    process_result: SapIsuProcessResultOut | None = None


class DunningRunRequest(BaseModel):
    as_of_date: date | None = None


class DunningNoticeOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    notice_number: str
    bill_id: int
    invoice_number: str | None = None
    bill_status: BillStatus | None = None
    customer_id: int
    customer_name: str | None = None
    connection_id: int
    connection_account_number: str | None = None
    dunning_level: int
    level_label: str
    days_overdue: int
    amount_due: Decimal
    status: DunningNoticeStatus
    work_order_id: int | None = None
    run_reference: str
    issued_by_email: str | None = None
    issued_at: datetime
    cleared_at: datetime | None = None


class DunningRunOut(BaseModel):
    run_reference: str
    as_of_date: date
    bills_evaluated: int
    notices_created: int
    notices_by_level: dict[str, int]
    work_orders_created: list[str]
    cleared_notices: int
    notices: list[DunningNoticeOut]


class PlausibilityCheckOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    meter_reading_id: int
    connection_id: int
    connection_account_number: str | None = None
    customer_name: str | None = None
    meter_serial: str | None = None
    billing_period: str | None = None
    reading_date: date | None = None
    reading_reason: MeterReadingReason | None = None
    current_reading_kwh: Decimal | None = None
    status: PlausibilityStatus
    days_since_last_reading: int | None = None
    avg_daily_kwh: Decimal | None = None
    expected_kwh: Decimal | None = None
    lower_limit_kwh: Decimal | None = None
    upper_limit_kwh: Decimal | None = None
    actual_kwh: Decimal
    deviation_percent: Decimal | None = None
    reason: str
    original_reading_kwh: Decimal | None = None
    resolution_note: str | None = None
    resolved_at: datetime | None = None
    checked_at: datetime


class PlausibilityResolveRequest(BaseModel):
    action: Literal["approve", "correct"]
    corrected_reading_kwh: Decimal | None = Field(default=None, ge=0)
    note: str | None = Field(default=None, max_length=255)


class MoveInMeterSpec(BaseModel):
    meter_type: MeterType = MeterType.single_phase
    manufacturer: str = Field(min_length=1, max_length=100)
    model_number: str = Field(min_length=1, max_length=100)
    multiplier: Decimal = Field(default=Decimal("1.00"), gt=0)
    meter_serial: str | None = Field(default=None, max_length=64)


class MoveInRequest(BaseModel):
    customer_id: int
    move_in_date: date
    initial_reading_kwh: Decimal = Field(ge=0)
    premise_connection_id: int | None = None
    connection_type: ConnectionType | None = None
    service_address: str | None = Field(default=None, max_length=255)
    feeder_zone: str | None = Field(default=None, max_length=100)
    sanctioned_load_kw: Decimal | None = Field(default=None, gt=0)
    tariff_plan_id: int | None = None
    meter_id: int | None = None
    new_meter: MoveInMeterSpec | None = None
    notes: str | None = Field(default=None, max_length=1000)


class MoveInOut(BaseModel):
    connection: ConnectionOut
    meter_id: int
    meter_serial: str
    move_in_reading_id: int
    initial_reading_kwh: Decimal
    sap_sync_queued: bool


class MoveOutRequest(BaseModel):
    connection_id: int
    move_out_date: date
    final_reading_kwh: Decimal | None = Field(default=None, ge=0)
    reason: str | None = Field(default=None, max_length=200)
    generate_final_bill: bool = True


class MoveOutOut(BaseModel):
    connection_id: int
    account_number: str
    status: ConnectionStatus
    final_reading_id: int | None = None
    final_reading_kwh: Decimal | None = None
    consumption_kwh: Decimal | None = None
    plausibility_status: PlausibilityStatus | None = None
    final_billing_status: str
    final_billing_note: str | None = None
    final_bill_id: int | None = None
    final_invoice_number: str | None = None
    final_bill_total: Decimal | None = None
    sap_sync_queued: bool
