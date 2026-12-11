"""Pure mapping functions: local ERP records -> SAP IS-U object payloads.

Every function here only reads the objects it is given and returns plain dicts, so the
payloads can be unit tested and inspected (they are stored on the outbox job) without a
database or an SAP system.

Field names follow well-known SAP IS-U / S/4HANA Utilities and Business Partner terms
(BusinessPartner, ContractAccount, ConnectionObject, Premise, Installation, Contract,
Division, RateCategory, MeterReadingReason, SerialNumber ...). They are *not* a
guaranteed wire format: the exact OData service, entity set and property names differ by
SAP release (ECC 6.0 IS-U vs. S/4HANA Utilities), by the APIs a customer activated and
by their own Gateway services. Check each payload against the target system's $metadata
before going live. Properties prefixed with ``ZZ_`` follow the SAP naming convention for
customer extension fields and only exist if the customer added them.

Code values (business partner category, meter reading reasons, premise types ...) are
the usual standard-customizing values but are configurable in SAP; verify them too.
"""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Any

from app.models import (
    Bill,
    ConnectionStatus,
    ConnectionType,
    Customer,
    ElectricityConnection,
    Meter,
    MeterReading,
    MeterReadingReason,
    Payment,
    PaymentStatus,
    ReadingSource,
)

# SAP object types used for links and client calls.
BUSINESS_PARTNER = "BusinessPartner"
CONTRACT_ACCOUNT = "ContractAccount"
CONNECTION_OBJECT = "ConnectionObject"
PREMISE = "Premise"
INSTALLATION = "Installation"
CONTRACT = "Contract"
DEVICE = "Device"
METER_READING_DOCUMENT = "MeterReadingDocument"
PRINT_DOCUMENT = "PrintDocument"
PAYMENT_DOCUMENT = "PaymentDocument"

SAP_OBJECT_TYPES = (
    BUSINESS_PARTNER,
    CONTRACT_ACCOUNT,
    CONNECTION_OBJECT,
    PREMISE,
    INSTALLATION,
    CONTRACT,
    DEVICE,
    METER_READING_DOCUMENT,
    PRINT_DOCUMENT,
    PAYMENT_DOCUMENT,
)

# Business partner categories (standard: 1 = person, 2 = organization, 3 = group).
BP_CATEGORY_PERSON = "1"
BP_CATEGORY_ORGANIZATION = "2"

# Meter reading reasons as delivered in standard IS-U customizing
# (01 periodic, 06 move-in, 03 final reading at move-out, 09 interim without billing).
METER_READING_REASON_CODES: dict[MeterReadingReason, str] = {
    MeterReadingReason.periodic: "01",
    MeterReadingReason.move_in: "06",
    MeterReadingReason.move_out: "03",
    MeterReadingReason.interim: "09",
}

# Meter reading type: who took the reading. Example values; customizing-dependent.
METER_READING_TYPE_CODES: dict[ReadingSource, str] = {
    ReadingSource.manual: "01",  # meter reading by the utility
    ReadingSource.smart_ami: "03",  # automatic (AMI/MDM)
    ReadingSource.estimated: "02",  # estimated reading
}

# Premise type per connection type (customer-specific customizing; placeholders).
PREMISE_TYPE_CODES: dict[ConnectionType, str] = {
    ConnectionType.residential: "01",
    ConnectionType.commercial: "02",
    ConnectionType.industrial: "03",
}

_ORGANIZATION_CONNECTION_TYPES = {ConnectionType.commercial, ConnectionType.industrial}


def _iso(value: date | datetime | None) -> str | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.date().isoformat()
    return value.isoformat()


def _amount(value: Decimal | int | float | None) -> str:
    return str(Decimal(str(value or 0)).quantize(Decimal("0.01")))


def _drop_none(data: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in data.items() if v is not None}


def _split_name(full_name: str) -> tuple[str, str]:
    parts = full_name.strip().split()
    if len(parts) <= 1:
        return "", full_name.strip()
    return " ".join(parts[:-1]), parts[-1]


def infer_bp_category(connection_types: list[ConnectionType]) -> str:
    """Organization if the customer holds any commercial/industrial connection.

    The local customer record has no person/organization flag, so this is a heuristic;
    it can be replaced once customers carry an explicit partner type.
    """
    if any(t in _ORGANIZATION_CONNECTION_TYPES for t in connection_types):
        return BP_CATEGORY_ORGANIZATION
    return BP_CATEGORY_PERSON


def map_business_partner(
    customer: Customer,
    *,
    bp_category: str = BP_CATEGORY_PERSON,
    country: str = "",
) -> dict[str, Any]:
    """Customer -> Business Partner (general data, address, communication).

    The national ID is deliberately not sent; map it to a BP identification only if the
    customer's process requires it.
    """
    payload: dict[str, Any] = {
        "BusinessPartnerCategory": bp_category,
        "SearchTerm1": customer.customer_code[:20],
        "BusinessPartnerIDByExtSystem": customer.customer_code,
    }
    if bp_category == BP_CATEGORY_ORGANIZATION:
        payload["OrganizationBPName1"] = customer.full_name[:40]
    else:
        first, last = _split_name(customer.full_name)
        payload["FirstName"] = first[:40] or None
        payload["LastName"] = last[:40]
    payload["to_BusinessPartnerAddress"] = [
        _drop_none(
            {
                "StreetName": customer.address[:60],
                "CityName": customer.city[:40],
                "PostalCode": customer.postal_code[:10],
                "Country": country or None,
                "to_EmailAddress": [{"EmailAddress": customer.email}],
                "to_PhoneNumber": [{"PhoneNumber": customer.phone[:30]}],
            }
        )
    ]
    return _drop_none(payload)


def map_contract_account(
    customer: Customer,
    *,
    business_partner_key: str,
    company_code: str = "",
) -> dict[str, Any]:
    """Customer -> FI-CA Contract Account owned by the business partner."""
    return _drop_none(
        {
            "BusinessPartner": business_partner_key,
            "ContractAccountCategory": "01",  # e.g. standard/individual account
            "ContractAccountName": f"{customer.full_name} ({customer.customer_code})"[:35],
            "CompanyCode": company_code or None,
            "LegacyContractAccount": customer.customer_code,
        }
    )


def map_connection_object(connection: ElectricityConnection) -> dict[str, Any]:
    """Connection -> Connection Object (the building / service address)."""
    customer = connection.customer
    return _drop_none(
        {
            "ExternalReference": connection.account_number,
            "StreetName": connection.service_address[:60],
            "CityName": customer.city[:40] if customer else None,
            "PostalCode": customer.postal_code[:10] if customer else None,
            "ZZ_FeederZone": connection.feeder_zone,
        }
    )


def map_premise(connection: ElectricityConnection, *, connection_object_key: str) -> dict[str, Any]:
    """Connection -> Premise inside the connection object."""
    return {
        "ConnectionObject": connection_object_key,
        "PremiseType": PREMISE_TYPE_CODES.get(connection.connection_type, "01"),
        "ExternalReference": connection.account_number,
    }


def map_installation(
    connection: ElectricityConnection,
    *,
    premise_key: str,
    division: str,
) -> dict[str, Any]:
    """Connection -> Installation (rate category taken from the tariff code)."""
    tariff = connection.tariff_plan
    return _drop_none(
        {
            "Premise": premise_key,
            "Division": division,
            "RateCategory": tariff.code[:10] if tariff else None,
            "BillingClass": connection.connection_type.value[:4].upper(),
            "ZZ_SanctionedLoadKW": _amount(connection.sanctioned_load_kw),
            "ExternalReference": connection.account_number,
        }
    )


def contract_move_out_date(connection: ElectricityConnection) -> date | None:
    """Move-out date of a closed connection (from its closed event, else updated_at)."""
    if connection.status != ConnectionStatus.closed:
        return None
    closed_events = [e for e in (connection.events or []) if e.event_type.value == "closed"]
    if closed_events:
        return max(e.occurred_at for e in closed_events).date()
    return connection.updated_at.date() if connection.updated_at else None


def map_contract(
    connection: ElectricityConnection,
    *,
    contract_account_key: str,
    installation_key: str,
    division: str,
    company_code: str = "",
    move_out_date: date | None = None,
) -> dict[str, Any]:
    """Connection -> utility Contract (created by a move-in in IS-U)."""
    move_in = connection.connected_at or connection.created_at
    return _drop_none(
        {
            "ContractAccount": contract_account_key,
            "Installation": installation_key,
            "Division": division,
            "CompanyCode": company_code or None,
            "MoveInDate": _iso(move_in),
            "MoveOutDate": _iso(move_out_date),
            "ExternalReference": connection.account_number,
        }
    )


def map_device(meter: Meter, *, installation_key: str | None) -> dict[str, Any]:
    """Meter -> Device (equipment with serial number and one kWh register)."""
    return _drop_none(
        {
            "SerialNumber": meter.meter_serial,
            "Manufacturer": meter.manufacturer[:30],
            "ManufacturerModelNumber": meter.model_number[:20],
            "ZZ_MeterType": meter.meter_type.value,
            "Installation": installation_key,
            "InstallationDate": _iso(meter.installed_at),
            "RemovalDate": _iso(meter.removed_at),
            "DeviceStatus": meter.status.value,
            "Registers": [
                {
                    "Register": "001",
                    "UnitOfMeasure": "KWH",
                    "RegisterFactor": str(meter.multiplier),
                    "PreDecimalPlaces": 7,
                    "DecimalPlaces": 2,
                }
            ],
        }
    )


def map_meter_reading(
    reading: MeterReading,
    *,
    device_key: str,
    serial_number: str,
    implausible_note: str | None = None,
) -> dict[str, Any]:
    """Meter reading -> Meter Reading Result (MR document) for register 001."""
    note = implausible_note or (reading.notes[:40] if reading.notes else None)
    return _drop_none(
        {
            "DeviceID": device_key,
            "SerialNumber": serial_number,
            "Register": "001",
            "MeterReadingDate": _iso(reading.reading_date),
            "MeterReadingResult": str(reading.current_reading_kwh),
            "MeterReadingReason": METER_READING_REASON_CODES.get(reading.reading_reason, "01"),
            "MeterReadingType": METER_READING_TYPE_CODES.get(reading.reading_source, "01"),
            "MeterReadingNote": note,
            "ConsumptionKWH": str(reading.consumption_kwh),
            "ExternalReference": f"MR-{reading.id}",
        }
    )


def map_billing_document(
    bill: Bill,
    *,
    contract_account_key: str,
    contract_key: str,
    currency: str,
) -> dict[str, Any]:
    """Bill -> billing / print document with its line items.

    In a full IS-U deployment SAP bills from its own MR results; pushing externally
    computed invoices is usually done as FI-CA posting documents (external billing).
    Choose one of the two per deployment so customers are not billed twice.
    """
    return {
        "ContractAccount": contract_account_key,
        "Contract": contract_key,
        "DocumentDate": _iso(bill.issue_date),
        "NetDueDate": _iso(bill.due_date),
        "BillingPeriod": bill.billing_period,
        "Currency": currency,
        "ConsumptionKWH": str(bill.consumption_kwh),
        "NetAmount": _amount(bill.subtotal),
        "TaxAmount": _amount(bill.tax_amount),
        "TotalAmount": _amount(bill.total_amount),
        "IsEstimated": bool(bill.is_estimated),
        "ExternalReference": bill.invoice_number,
        "Items": [
            {
                "ItemNumber": index,
                "LineType": item.line_type.value,
                "Description": item.description[:50],
                "Quantity": str(item.quantity),
                "UnitRate": str(item.unit_rate),
                "Amount": _amount(item.amount),
            }
            for index, item in enumerate(bill.line_items or [], start=1)
        ],
    }


def map_payment(
    payment: Payment,
    *,
    contract_account_key: str,
    cleared_documents: list[tuple[str, str, Decimal]],
    currency: str,
) -> dict[str, Any]:
    """Payment -> FI-CA payment document clearing the given print documents.

    ``cleared_documents`` holds (print document key, invoice number, amount) per bill.
    """
    return _drop_none(
        {
            "ContractAccount": contract_account_key,
            "PostingDate": _iso(payment.paid_at),
            "Amount": _amount(payment.amount),
            "Currency": currency,
            "PaymentMethod": payment.payment_method.value,
            "ExternalReference": payment.receipt_number,
            "PaymentReference": payment.reference_number,
            "UnappliedAmount": _amount(payment.unapplied_credit),
            "IsReversed": payment.status != PaymentStatus.completed,
            "ReversalReason": payment.reversal_reason,
            "ClearingItems": [
                {"PrintDocument": key, "ExternalReference": invoice, "ClearedAmount": _amount(amount)}
                for key, invoice, amount in cleared_documents
            ],
        }
    )
